#!/usr/bin/env python3
"""
check-deny-fallback.py — Detection deny-sans-repli au demarrage (#4340).

Incident fondateur (po-2027/CoursIA, 24/10) : `NotebookEdit` deny + regle
designant le MCP `jupyter-papermill` comme repli canonique unique... qui
n'a jamais ete provisionne. Rien ne l'a detecte pendant des semaines ; la
lane a normalise un fallback interdit (bytesplice JSON du .ipynb). User
verbatim : « Pas d'excuse, pas de workaround. »

Ce qu'on verifie, pour chaque outil deny dont une regle designe un repli
canonique unique (DENY_FALLBACK_MAP ci-dessous) :

  1. l'outil est-il deny sur ce siege ? (union des scopes settings)
  2. si oui, le serveur repli est-il configure ? (.mcp.json du workspace,
     puis scopes local/user de ~/.claude.json)
  3. si oui, repond-il ? -> HANDSHAKE stdio reel (initialize puis
     tools/list). Jamais les drapeaux : `disabled: true` dans une entree
     .mcp.json est INERTE sur un siege Claude Code (drapeau VS Code/Roo,
     mesure po-2025 24/10 13:47Z) — seule l'emplacement 3
     (projects[<ws>].disabledMcpServers) desactive effectivement un
     serveur sur ce siege. L'entree projects[<ws>] se retrouve par cle
     NORMALISEE (Claude Code ecrit `d:/ws`, os.getcwd() rend `D:\\ws`) et
     ne compte que si Claude Code l'a ecrite (#4481, 05/11) : une entree
     sans aucun champ du harnais, posee par un script, est inerte.

Sorties par entree mappee :
    NOT-REQUIRED            aucun notebook dans le workspace
    UNMEASURED              parcours du workspace en echec (chemin absent, acces
                            refuse) : besoin non mesure, exit 1 -- jamais lu comme
                            zero notebook ; les autres entrees restent mesurees
                            ; la synthese affiche [INCOMPLETE], jamais [CLEAN]
    INERT                 outil non deny sur ce siege (le workspace decide)
    OK                      deny + repli configure + handshake + >=1 outil
    DENY-WITHOUT-FALLBACK   deny + aucune config du serveur  -> incident po-2027
    FALLBACK-DISABLED-SEAT  deny + config mais le siege coupe le serveur :
                            `disabledMcpServers` (emplacement 3) OU la cle
                            `deniedMcpServers` d'un fichier settings (#6089).
                            Le fichier qui le dit est nomme : un repli coupe
                            sur intention n'est PAS un repli muet.
    FALLBACK-DEAF           deny + config mais handshake muet/erreur/0 outil

La cle `deniedMcpServers` est lue par le lecteur partage
`denied_mcp_servers.py` -- les trois fichiers settings que le client lit
(scope local du projet, scope projet, scope user). Une entree de forme
`serverCommand` / `serverUrl` ne nomme pas un serveur : elle est RAPPORTEE
comme non lue, jamais ignoree en silence.

Decision user consignee (#5365) : deny-fallback-decisions.json, livre a cote
du script, porte les arbitrages deja rendus (cle machine + workspace + outil,
answer "no"). Un finding qui en porte un se rapporte [DECIDED] au lieu de
[ACTION] ... ouvrir une entree registre : la question est repondue, la
capacite reste BLOQUEE. Statut et exit ne changent pas -- la sonde ne passe
jamais verte par cette voie. Fichier absent = conduite d'origine ; fichier
illisible = aucune decision appliquee + [WARN] (la demande d'arbitrage reste).

Usage:
    python check-deny-fallback.py                              # siege courant
    python check-deny-fallback.py --workspace <chemin>         # autre workspace
    python check-deny-fallback.py --json                       # machine-readable
    python check-deny-fallback.py --timeout 60                 # handshake plus long
    python check-deny-fallback.py --selftest                   # fixture synthetique

--workspace attend un CHEMIN de dossier. Un nom sans separateur, resolu
depuis le repertoire courant, designe un dossier qui n'existe pas : la sonde
refuse l'argument avant toute mesure (#5920), exit 1, avec l'attendu nomme.

Exit codes: 0 = rien a signaler, 2 = >=1 finding, 1 = erreur d'instrument
(ou argument refuse : --workspace sans chemin).

Le timeout par defaut (30 s) delibere sur le CONNECT_TIMEOUT de l'hote
Claude Code : un serveur plus lent que le cutoff de l'hote est un repli
effectivement absent, pas un repli lent.
"""

import argparse
import contextlib
import importlib.util
import io
import json
import os
import platform
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

EXIT_CLEAN = 0
EXIT_ERROR = 1
EXIT_FINDINGS = 2

DEFAULT_TIMEOUT = 30.0

# Regle -> repli canonique unique. Une regle qui designe un repli sans
# verifier son provisioning reproduit l'incident po-2027 ; chaque entree
# ci-dessous est couverte par la sonde au demarrage.
DENY_FALLBACK_MAP = {
    "NotebookEdit": {
        "mcp_server": "jupyter-papermill",
        "rule": "harnais-tightening.md §2 (NotebookEdit deny → MCP maison, pas de fallback)",
    },
}

FINDING_STATUSES = {"missing-config", "disabled-seat", "deaf"}

# Decisions user consignees (#5365) : fichier livre a cote du script. Champs
# obligatoires d'une entree ; seul answer == "no" ferme la demande d'arbitrage
# (le repli n'est pas a provisionner sur ce siege).
DEFAULT_DECISIONS_FILE = Path(__file__).with_name("deny-fallback-decisions.json")
DECISION_FIELDS = ("machine", "workspace", "tool", "answer", "decided_on", "question")

# Champs que Claude Code ecrit dans CHAQUE entree projects[<ws>] qu'il cree
# (mesure ai-01 05/11, CC 2.1.283 : 7 cles sur 7 les portent). Une entree qui
# n'en porte aucun a ete ecrite par autre chose et le harnais ne la lit pas :
# po-2028 (#4481) portait projects["D:\\dev\\roo-extensions"] = seulement
# disabledMcpServers, pose par un script de lane le 22/10, alors que le serveur
# designe se charge et repond (trois mesures, c.6659165363).
CC_PROJECT_MARKERS = (
    "allowedTools", "hasTrustDialogAccepted",
    "enabledMcpjsonServers", "disabledMcpjsonServers",
)

def load_json(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def _load_denied_reader():
    """Le lecteur partage de `deniedMcpServers` (#6089) -- un seul, pour trois."""
    path = Path(__file__).resolve().parent / "denied_mcp_servers.py"
    spec = importlib.util.spec_from_file_location("denied_mcp_servers", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def user_home():
    """Le repertoire personnel du siege (injection possible pour les tests)."""
    return Path.home()


def load_json_or_none(path, errors):
    """None si absent ; erreur enregistree si present mais illisible."""
    p = Path(path)
    if not p.is_file():
        return None
    try:
        return load_json(p)
    except Exception as exc:  # noqa: BLE001 - instrument fail-closed
        errors.append(f"illisible: {path} ({exc})")
        return None


def settings_deny_entries(workspace):
    """Union des permissions.deny des scopes settings (user, projet, local).

    Claude Code unionne les regles de permission entre scopes et deny gagne :
    un deny dans N'IMPORTE QUEL scope active l'obligation de repli.
    Retourne (entries | None, errors) — None = aucun settings lisible.
    """
    candidates = [
        Path.home() / ".claude" / "settings.json",
        Path(workspace) / ".claude" / "settings.json",
        Path(workspace) / ".claude" / "settings.local.json",
    ]
    entries, errors, seen_any = [], [], False
    for path in candidates:
        data = load_json_or_none(path, errors)
        if data is None:
            continue
        seen_any = True
        perms = data.get("permissions") or {}
        deny = perms.get("deny") or []
        if isinstance(deny, list):
            entries.extend(d for d in deny if isinstance(d, str))
    return (entries if seen_any else None), errors


def tool_is_denied(entries, tool):
    """Match 'Tool', 'Tool(...)' — frontiere '(' pas '\\b' (cf. word-boundary #1798)."""
    for entry in entries:
        if entry == tool or entry.startswith(tool + "("):
            return True
    return False


def _project_key(path):
    """Forme de comparaison d'une cle projects : separateurs, casse, slash final.

    Explicite plutot que os.path.normcase, qui ne convertit rien hors Windows
    (le selftest tourne aussi sous Linux en CI). Le repli de casse est
    voulu pour les sieges Windows de la flotte ; sur un systeme de fichiers
    sensible a la casse il est plus permissif que l'hote (review #4566).
    """
    return str(path).replace("\\", "/").rstrip("/").lower()


def project_entries(user_config, workspace):
    """Entrees projects[...] qui designent ce workspace : (ecrites par CC, etrangeres).

    Chaque liste porte des paires (cle, entree). Une correspondance exacte
    rate l'entree de Claude Code (`d:/ws` contre `D:\\ws`) ; une entree sans
    aucun champ CC_PROJECT_MARKERS est etrangere (#4481).
    """
    wanted = _project_key(workspace)
    managed, foreign = [], []
    for key, entry in ((user_config or {}).get("projects") or {}).items():
        if not isinstance(entry, dict) or _project_key(key) != wanted:
            continue
        if any(marker in entry for marker in CC_PROJECT_MARKERS):
            managed.append((key, entry))
        else:
            foreign.append((key, entry))
    return managed, foreign


def resolve_server(workspace, user_config, server_name, errors):
    """Resolution dans l'ordre canonique : .mcp.json projet > local > user.

    Retourne (entry | None, source | None). Les drapeaux de l'entree
    (disabled etc.) ne sont PAS lus ici : inertes sur siege Claude Code,
    seul le handshake decide (#4340 point 2).
    """
    ws_mcp = load_json_or_none(Path(workspace) / ".mcp.json", errors)
    if isinstance(ws_mcp, dict):
        entry = (ws_mcp.get("mcpServers") or {}).get(server_name)
        if isinstance(entry, dict):
            return entry, ".mcp.json"
    managed, _ = project_entries(user_config, workspace)
    for key, proj in managed:
        entry = (proj.get("mcpServers") or {}).get(server_name)
        if isinstance(entry, dict):
            return entry, f"~/.claude.json projects[{key}].mcpServers"
    entry = ((user_config or {}).get("mcpServers") or {}).get(server_name)
    if isinstance(entry, dict):
        return entry, "~/.claude.json mcpServers"
    return None, None


def seat_disabled_servers(user_config, workspace):
    """(desactives par une entree CC, {serveur: cle} desactives par une entree etrangere)."""
    managed, foreign = project_entries(user_config, workspace)

    def names(entry):
        return [d for d in (entry.get("disabledMcpServers") or []) if isinstance(d, str)]

    effective = [name for _, entry in managed for name in names(entry)]
    ignored = {name: key for key, entry in foreign for name in names(entry)}
    return effective, ignored


def _spawn_reader(proc, lines):
    """Thread lecteur stdout : pousse chaque ligne vers la file (drain oblige)."""
    try:
        for line in proc.stdout:
            lines.put(line)
    except Exception:
        pass
    lines.put(None)  # EOF


def handshake(entry, timeout):
    """Handshake MCP stdio reel : initialize -> notifications/initialized -> tools/list.

    Retourne (ok, detail) ; detail porte serverInfo et le compte d'outils.
    stdin reste OUVERT jusqu'a la fin de la sonde (un EOF declenche le
    watchdog stdin de certains serveurs avant leur reponse), stderr est
    derire vers fichier (un pipe plein gelerait le serveur).
    """
    command = entry.get("command")
    args = entry.get("args") or []
    if not isinstance(command, str) or not command:
        return False, "entree sans 'command'"
    cmd = [command] + [str(a) for a in args]

    env = dict(os.environ)
    extra_env = entry.get("env") or {}
    if isinstance(extra_env, dict):
        env.update({str(k): str(v) for k, v in extra_env.items()})
    cwd = entry.get("cwd") if isinstance(entry.get("cwd"), str) else None

    stderr_file = tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace")
    try:
        proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=stderr_file, env=env, cwd=cwd,
        )
    except Exception as exc:  # noqa: BLE001 - spawn rate = repli absent
        stderr_file.close()
        return False, f"spawn echoue: {exc}"

    lines = queue.Queue()
    threading.Thread(target=_spawn_reader, args=(proc, lines), daemon=True).start()

    def send(payload):
        try:
            proc.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
            proc.stdin.flush()
            return True
        except Exception:
            return False

    deadline = time.monotonic() + timeout

    def read_response(expect_id):
        """Attend la reponse JSON-RPC d'identifiant expect_id (notifications sautees)."""
        while time.monotonic() < deadline:
            remaining = max(0.0, deadline - time.monotonic())
            try:
                raw = lines.get(timeout=min(remaining, 1.0))
            except queue.Empty:
                if proc.poll() is not None:
                    return ("dead", None)
                continue
            if raw is None:
                return ("eof", None)
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(msg, dict) or msg.get("id") != expect_id:
                continue
            if "error" in msg:
                return ("rpc-error", msg["error"])
            return ("ok", msg.get("result"))
        return ("timeout", None)

    def stderr_tail(max_chars=300):
        try:
            stderr_file.seek(0)
            text = (stderr_file.read() or "").strip()
        except Exception:
            text = ""
        return text[-max_chars:]

    init_req = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "check-deny-fallback", "version": "1.0.0"},
        },
    }
    try:
        if not send(init_req):
            return False, f"stdin ferme avant initialize ({stderr_tail()})"
        status, result = read_response(1)
        if status != "ok":
            return False, f"initialize: {status} ({stderr_tail()})"
        server_info = (result or {}).get("serverInfo") or {}
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        if not send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}):
            return False, f"stdin ferme avant tools/list ({stderr_tail()})"
        status, result = read_response(2)
        if status != "ok":
            return False, f"tools/list: {status} ({stderr_tail()})"
        tools = (result or {}).get("tools")
        if not isinstance(tools, list) or len(tools) == 0:
            return False, f"tools/list repond 0 outil ({stderr_tail()})"
        name = server_info.get("name", "?")
        return True, f"handshake OK — {name}, {len(tools)} outil(s)"
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        stderr_file.close()


def load_decisions(source, machine, workspace):
    """Decisions user consignees pour CE siege : ({outil: entree}, avertissement | None).

    Cle d'une decision : machine (platform.node(), casse indifferente) + nom
    du dossier du workspace + outil. source = chemin du fichier, None (le
    fichier livre avec la sonde) ou une liste d'entrees (selftest). Fichier
    absent = aucune decision, sans avertissement (conduite d'origine).
    Fichier illisible = aucune decision appliquee ; entree de forme
    inattendue = cette entree ignoree -- et l'ecart est rapporte : on ne
    remplace jamais une demande d'arbitrage par un silence.
    """
    if source is None:
        source = DEFAULT_DECISIONS_FILE
    if isinstance(source, (list, tuple)):
        entries, label = list(source), "decisions"
    else:
        path = Path(source)
        if not path.is_file():
            return {}, None
        try:
            entries = load_json(path)["decisions"]
            if not isinstance(entries, list):
                raise ValueError("cle 'decisions' absente ou non liste")
        except Exception as exc:  # noqa: BLE001 - fail-closed : rien n'est applique
            return {}, f"{path.name} illisible ({exc})"
        label = path.name
    wanted_machine = str(machine).strip().lower()
    wanted_workspace = Path(workspace).name.strip().lower()
    found, warning = {}, None
    for index, entry in enumerate(entries):
        if not (isinstance(entry, dict) and all(
                isinstance(entry.get(f), str) and entry.get(f).strip() for f in DECISION_FIELDS)):
            warning = (f"{label}: entree #{index + 1} de forme inattendue "
                       f"(champs attendus : {', '.join(DECISION_FIELDS)}), ignoree")
            continue
        if (entry["machine"].strip().lower() == wanted_machine
                and entry["workspace"].strip().lower() == wanted_workspace):
            found.setdefault(entry["tool"], entry)
    return found, warning


def notebook_count_bounded(workspace):
    """Retourne 0 ou 1 (au moins un) ; une erreur de parcours leve OSError.

    Sans onerror, os.walk avale l'echec du parcours (chemin absent, acces
    refuse) et rend zero fichier : la sonde conclurait NOT-REQUIRED sur un
    workspace qu'elle n'a pas lu. run_check rattrape OSError en UNMEASURED.
    """
    def fail(exc):
        raise exc

    for root, dirs, files in os.walk(workspace, onerror=fail):
        dirs[:] = [d for d in dirs if d not in {".git", "node_modules", ".tmp"}
                   and not (Path(root).name == ".claude" and d == "worktrees")]
        if any(name.endswith(".ipynb") for name in files):
            return 1
    return 0


def workspace_arg_error(value):
    """--workspace attend un CHEMIN de dossier, pas un nom de workspace.

    Un nom sans separateur, resolu depuis le repertoire courant, designe un
    dossier qui n'existe pas : la sonde rendait UNMEASURED (exit 1) et sa
    synthese affichait quand meme [CLEAN] -- un lecteur prenait le siege pour
    propre (#5920). Refus avant toute mesure, avec l'attendu nomme.
    """
    if os.path.isdir(value):
        return None
    if "/" in value or "\\" in value:
        return None
    return (f"--workspace {value!r} : attendu : un chemin (dossier du workspace), "
            f"pas un nom -- le chemin est resolu depuis le repertoire courant "
            f"(cwd : {os.getcwd()})")


def run_check(workspace, timeout, settings_override=None, user_config_override=None,
              decisions=None, denied_override=None):
    """Retourne (records, exit_code). Lecture seule hors handshake (spawn du repli).

    decisions : None = le fichier de decisions livre avec la sonde ; une liste
    d'entrees ou un chemin = fixtures hermetiques (selftest).

    denied_override : None = la coupe sur intention est lue sur le disque
    (fichiers settings du siege) ; un etat = fixture hermetique (selftest).
    """
    errors = []
    records = []

    if settings_override is not None:
        entries = settings_override
    else:
        entries, errs = settings_deny_entries(workspace)
        errors.extend(errs)

    user_config = None
    if user_config_override is not None:
        user_config = user_config_override
    else:
        user_config = load_json_or_none(Path.home() / ".claude.json", errors)
        if user_config is None:
            # absent = pas de config user ; seulement erreur si vraiment illisible
            user_config = {} if not errors else None

    if errors:
        for err in errors:
            print(f"[ERROR] settings/config: {err}")
        return records, EXIT_ERROR
    if entries is None:
        print("[ERROR] aucun settings lisible (~/.claude/settings.json absent ou illisible)")
        return records, EXIT_ERROR
    if not isinstance(user_config, dict):
        user_config = {}

    disabled_seat, disabled_foreign = seat_disabled_servers(user_config, workspace)

    # La coupe sur INTENTION (#6089) : `deniedMcpServers` dans les fichiers
    # settings du siege. Elle se lit AVEC les memes surfaces que le deny, et
    # elle dit l'inverse du muet : le serveur ne demarre pas, il a ete coupe.
    if denied_override is not None:
        denied_state = denied_override
    else:
        denied_state = _load_denied_reader().read_denied_servers(workspace, home=user_home())
    if denied_state.get("errors"):
        for err in denied_state["errors"]:
            print(f"[ERROR] settings: {err}")
        return records, EXIT_ERROR
    denied = denied_state.get("denied") or {}

    applicable, decisions_warning = load_decisions(decisions, platform.node(), workspace)

    for tool, spec in DENY_FALLBACK_MAP.items():
        server = spec["mcp_server"]
        record = {"tool": tool, "mcp_server": server, "rule": spec["rule"]}
        records.append(record)

        if tool == "NotebookEdit":
            record["workspace"] = str(workspace)
            try:
                count = notebook_count_bounded(workspace)
            except OSError as exc:
                record["status"] = "unmeasured"
                record["detail"] = (
                    f"parcours de {workspace} en echec ({exc.__class__.__name__}: {exc}) "
                    f"— besoin en notebooks non mesure, jamais lu comme zero notebook"
                )
                continue
            record["notebooks"] = "0" if count == 0 else ">=1"
            if count == 0:
                record["status"] = "not-required"
                record["detail"] = f"0 .ipynb sous {workspace}"
                continue

        if not tool_is_denied(entries, tool):
            record["status"] = "inert"
            record["detail"] = "outil non deny sur ce siege — le workspace decide (#4340 point 4)"
            continue

        entry, source = resolve_server(workspace, user_config, server, errors)
        if errors:
            record["status"] = "error"
            record["detail"] = "; ".join(errors)
            continue
        if entry is None:
            record["status"] = "missing-config"
            record["detail"] = (
                f"'{server}' introuvable (.mcp.json du workspace, scopes local/user) — "
                f"incident po-2027 : le repli designe par la regle n'existe pas"
            )
            continue
        record["source"] = source
        if "disabled" in entry:
            record["flag_ignored"] = (
                "drapeau 'disabled' IGNORE : inert sur siege Claude Code "
                "(mesure po-2025 24/10, #4340 point 2) — le handshake decide"
            )
        if server in denied:
            # Coupe sur intention : le fichier qui le dit est nomme, et le
            # repli n'est pas « muet » — il ne demarre jamais.
            record["status"] = "disabled-seat"
            record["denied_by"] = list(denied[server])
            record["detail"] = (
                f"'{server}' configure ({source}) mais REFUSE par deniedMcpServers "
                f"dans {', '.join(denied[server])} — le serveur ne se chargera PAS "
                f"en session ; le repli est coupe sur intention, pas muet"
            )
            if server in disabled_seat:
                record["detail"] += (
                    " ; le serveur est aussi liste dans disabledMcpServers du siege"
                )
            continue
        if server in disabled_seat:
            record["status"] = "disabled-seat"
            record["detail"] = (
                f"'{server}' configure ({source}) mais liste dans disabledMcpServers "
                f"du siege — le serveur ne se chargera PAS en session"
            )
            continue
        if server in disabled_foreign:
            record["disable_ignored"] = (
                f"disabledMcpServers IGNORE : projects[{disabled_foreign[server]}] ne porte "
                f"aucun champ ecrit par Claude Code, le harnais ne la lit pas (#4481) — "
                f"le handshake decide ; retirer l'entree cote siege pour que la config dise vrai"
            )

        ok, detail = handshake(entry, timeout)
        record["status"] = "ok" if ok else "deaf"
        record["detail"] = detail

    # #5365 : une decision consignee repond deja a la demande d'arbitrage. Elle
    # ne touche ni le statut ni l'exit -- seulement la ligne d'action du rapport.
    for r in records:
        if decisions_warning:
            r["decisions_warning"] = decisions_warning
        if denied_state.get("unreadable"):
            r["denied_unreadable"] = denied_state["unreadable"]
        if (r.get("status") in FINDING_STATUSES
                and applicable.get(r["tool"], {}).get("answer") == "no"):
            r["decision"] = applicable[r["tool"]]

    exit_code = EXIT_CLEAN
    if any(r.get("status") in {"error", "unmeasured"} for r in records):
        exit_code = EXIT_ERROR
    elif any(r.get("status") in FINDING_STATUSES for r in records):
        exit_code = EXIT_FINDINGS
    return records, exit_code


STATUS_LABEL = {
    "not-required": "NOT-REQUIRED",
    "unmeasured": "UNMEASURED",
    "inert": "INERT",
    "ok": "OK",
    "missing-config": "DENY-WITHOUT-FALLBACK",
    "disabled-seat": "FALLBACK-DISABLED-SEAT",
    "deaf": "FALLBACK-DEAF",
    "error": "UNRESOLVED",
}


def report(records, as_json):
    if as_json:
        print(json.dumps(records, ensure_ascii=False, indent=2))
        return
    for r in records:
        label = STATUS_LABEL.get(r["status"], r["status"].upper())
        print(f"[{label}] {r['tool']} deny -> {r['mcp_server']}: {r['detail']}")
        if r.get("notebooks") == ">=1":
            print(f"    >=1 .ipynb sous {r['workspace']}")
        if r.get("source"):
            print(f"    source: {r['source']}")
        if r.get("flag_ignored"):
            print(f"    {r['flag_ignored']}")
        if r.get("disable_ignored"):
            print(f"    {r['disable_ignored']}")
        if r.get("decision"):
            print("    decision user consignee pour ce siege — aucune question ouverte")
    for warning in dict.fromkeys(r["decisions_warning"] for r in records if r.get("decisions_warning")):
        print(f"[WARN] fichier de decisions: {warning} — conduite par defaut (demande d'arbitrage)")
    # Les entrees de `deniedMcpServers` que ce lecteur ne sait pas nommer
    # (serverCommand / serverUrl) sont RAPPORTEES, jamais ignorees en
    # silence : un serveur coupe qu'on ne sait pas nommer reste inconnu.
    reported = set()
    for r in records:
        for item in r.get("denied_unreadable") or []:
            key = (item["source"], item["form"])
            if key in reported:
                continue
            reported.add(key)
            print(f"[WARN] deniedMcpServers: {item['source']} : entree de forme "
                  f"'{item['form']}' non lue (ni le serveur ni la coupe sont connus)")
    findings = [r for r in records if r.get("status") in FINDING_STATUSES]
    if findings:
        tools = ", ".join(f"{r['tool']} ({STATUS_LABEL[r['status']]})" for r in findings)
        print(f"[FINDINGS] {len(findings)} deny-sans-repli: {tools}")
        if all(r.get("decision") for r in findings):
            refs = ", ".join(f"{r['tool']}: {r['decision']['question']} "
                             f"({r['decision']['decided_on']})" for r in findings)
            print("[DECIDED] capacite BLOQUEE sur ce siege — jamais de workaround "
                  "(bytesplice JSON, NotebookEdit). Decision user consignee pour chaque "
                  f"finding ({refs}) : aucune question ouverte, pas d'entree registre a "
                  "ouvrir (#5365). Le statut reste un finding.")
        else:
            print("[ACTION] capacite BLOQUEE sur ce siege — jamais de workaround "
                  "(bytesplice JSON, NotebookEdit). Provisionner le repli (decision "
                  "par workspace, #4340 point 4) ouvrir une entree registre.")
    else:
        unmeasured = [r for r in records if r.get("status") == "unmeasured"]
        if unmeasured:
            print(f"[INCOMPLETE] {len(unmeasured)} besoin(s) non mesure(s) : le parcours a echec, "
                  "le besoin reste inconnu -- ni un siege propre ni un finding (#5920)")
        else:
            print("[CLEAN] aucun deny-sans-repli")


# --- Selftest : fixtures synthetiques, serveur MCP fake reel (handshake vrai) ---

FAKE_SERVER = """
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    if msg.get("method") == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {
            "protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
            "serverInfo": {"name": "fake-papermill", "version": "1.0"}}}), flush=True)
    elif msg.get("method") == "tools/list":
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {
            "tools": [{"name": "execute_notebook"}, {"name": "read_notebook"}]}}), flush=True)
"""


def _write_settings(path, deny):
    path.write_text(json.dumps({"permissions": {"deny": deny}}), encoding="utf-8")


def selftest():
    global user_home
    tmp = Path(tempfile.mkdtemp(prefix="check-deny-fallback-selftest-"))
    # Hermetique (#6089) : le home des scenarios est le repertoire temporaire,
    # sans settings. Sur un siege qui coupe `jupyter-papermill`, lire le vrai
    # home rendait rouges les scenarios qui attendent un handshake.
    real_home, user_home = user_home, lambda: tmp
    ws = tmp / "ws"
    ws.mkdir()
    (ws / "test.ipynb").write_text("{}", encoding="utf-8")
    fake = tmp / "fake_mcp_server.py"
    fake.write_text(FAKE_SERVER, encoding="utf-8")
    dead = tmp / "dead_server.py"
    dead.write_text("import sys; sys.exit(3)\n", encoding="utf-8")
    sys_exec = sys.executable.replace("\\", "/")

    def mcp_entry(script, extra=None):
        entry = {"type": "stdio", "command": sys_exec, "args": [str(script).replace("\\", "/")]}
        if extra:
            entry.update(extra)
        return entry

    failures = []

    def expect(name, records, code, want_status):
        got = {r["tool"]: r["status"] for r in records}
        if got.get("NotebookEdit") != want_status or code != want_code(want_status):
            failures.append(f"{name}: status={got.get('NotebookEdit')} exit={code} (attendu {want_status}/{want_code(want_status)})")
        else:
            print(f"  [OK] {name}")

    def want_code(status):
        return {"inert": EXIT_CLEAN, "ok": EXIT_CLEAN, "not-required": EXIT_CLEAN,
                "unmeasured": EXIT_ERROR}.get(status, EXIT_FINDINGS)

    # A. deny + .mcp.json canonique (sans drapeau) + serveur fake -> OK
    _write_settings(tmp / "stA.json", ["NotebookEdit"])
    (ws / ".mcp.json").write_text(json.dumps(
        {"mcpServers": {"jupyter-papermill": mcp_entry(fake)}}), encoding="utf-8")
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"], user_config_override={})
    expect("A deny+canonique+handshake", rec, code, "ok")
    rec_ok = [r for r in rec if r["tool"] == "NotebookEdit"][0]
    if "2 outil" not in rec_ok["detail"]:
        failures.append(f"A: compte d'outils absent du detail: {rec_ok['detail']}")

    # B. drapeau disabled:true dans l'entree -> IGNORE, handshake decide (po-2025 24/10)
    (ws / ".mcp.json").write_text(json.dumps(
        {"mcpServers": {"jupyter-papermill": mcp_entry(fake, {"disabled": True})}}), encoding="utf-8")
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"], user_config_override={})
    expect("B drapeau inert (disabled:true ignore)", rec, code, "ok")
    rec_b = [r for r in rec if r["tool"] == "NotebookEdit"][0]
    if not rec_b.get("flag_ignored"):
        failures.append("B: le drapeau disabled:true n'a pas ete signale comme ignore")

    # C. deny + aucune config -> DENY-WITHOUT-FALLBACK (incident po-2027)
    (ws / ".mcp.json").unlink()
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"], user_config_override={})
    expect("C deny sans config", rec, code, "missing-config")

    # C2. forme spec 'NotebookEdit(...)' matche aussi
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit(spec)"], user_config_override={})
    expect("C2 deny forme spec", rec, code, "missing-config")

    # D. config user-scope mais disabledMcpServers d'une entree ecrite par CC -> DISABLED-SEAT
    user_cfg = {
        "mcpServers": {"jupyter-papermill": mcp_entry(fake)},
        "projects": {str(ws): {"hasTrustDialogAccepted": True,
                               "disabledMcpServers": ["jupyter-papermill"]}},
    }
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"], user_config_override=user_cfg)
    expect("D disabledMcpServers (emplacement 3)", rec, code, "disabled-seat")

    # D2. meme entree CC sous une autre graphie du chemin (CC ecrit `d:/ws`, le
    # cwd rend `D:\ws`) -> toujours DISABLED-SEAT ; l'ancienne recherche exacte la ratait.
    other_form = str(ws).replace("\\", "/").upper() + "/"
    if other_form == str(ws):
        failures.append("D2: fixture degeneree, la cle alternative egale la cle exacte")
    cfg_d2 = {
        "mcpServers": {"jupyter-papermill": mcp_entry(fake)},
        "projects": {other_form: {"allowedTools": [],
                                  "disabledMcpServers": ["jupyter-papermill"]}},
    }
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"], user_config_override=cfg_d2)
    expect("D2 cle CC autre graphie", rec, code, "disabled-seat")

    # D3. cas po-2028 (#4481) : cle exacte mais entree etrangere (disabledMcpServers seul)
    # -> le disable est IGNORE et signale, le handshake decide -> OK
    cfg_d3 = {
        "mcpServers": {"jupyter-papermill": mcp_entry(fake)},
        "projects": {str(ws): {"disabledMcpServers": ["jupyter-papermill"]}},
    }
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"], user_config_override=cfg_d3)
    expect("D3 entree etrangere ignoree (po-2028)", rec, code, "ok")
    rec_d3 = [r for r in rec if r["tool"] == "NotebookEdit"][0]
    if "#4481" not in (rec_d3.get("disable_ignored") or ""):
        failures.append("D3: le disable etranger n'a pas ete signale comme ignore")

    # D4. repli configure en scope local sous la cle CC d'une autre graphie -> resolu, OK
    cfg_d4 = {"projects": {other_form: {"hasTrustDialogAccepted": True,
                                        "mcpServers": {"jupyter-papermill": mcp_entry(fake)}}}}
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"], user_config_override=cfg_d4)
    expect("D4 scope local cle CC autre graphie", rec, code, "ok")

    # D5. `deniedMcpServers` : le repli est COUPE sur intention (#6089). Ce
    # n'est pas un repli muet (DEAF) : le fichier qui le dit est nomme.
    def _text_of(records):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            report(records, False)
        return out.getvalue()

    (ws / ".mcp.json").write_text(json.dumps(
        {"mcpServers": {"jupyter-papermill": mcp_entry(fake)}}), encoding="utf-8")
    denied_d5 = {"denied": {"jupyter-papermill": [str(ws / ".claude" / "settings.local.json")]},
                 "unreadable": [], "errors": []}
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"],
                          user_config_override={}, denied_override=denied_d5)
    expect("D5 deniedMcpServers (coupe sur intention)", rec, code, "disabled-seat")
    rec_d5 = [r for r in rec if r["tool"] == "NotebookEdit"][0]
    if "REFUSE par deniedMcpServers" not in rec_d5["detail"] or \
            "settings.local.json" not in rec_d5["detail"]:
        failures.append(f"D5: le fichier qui coupe n'est pas nomme: {rec_d5['detail']!r}")

    # D6. une entree de `deniedMcpServers` d'une forme que le lecteur ne sait
    # pas nommer (serverCommand / serverUrl) : RAPPORTEE, jamais ignoree.
    denied_d6 = {"denied": {},
                 "unreadable": [{"source": str(ws / ".claude" / "settings.local.json"),
                                 "form": "serverCommand"}],
                 "errors": []}
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"],
                          user_config_override={}, denied_override=denied_d6)
    expect("D6 entree deniedMcpServers non lue (rapportee)", rec, code, "ok")
    text = _text_of(rec)
    if "[WARN] deniedMcpServers" not in text or "serverCommand" not in text:
        failures.append(f"D6: l'entree non lue n'est pas rapportee: {text!r}")

    # D7. un fichier settings illisible : l'etat des coupes est INCONNU, la
    # sonde ne conclut pas (exit 1) au lieu de pretendre que le repli est la.
    denied_d7 = {"denied": {}, "unreadable": [],
                 "errors": [f"{ws / '.claude' / 'settings.json'}: illisible"]}
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"],
                          user_config_override={}, denied_override=denied_d7)
    if code != EXIT_ERROR:
        failures.append(f"D7: un fichier de coupes illisible doit valoir exit 1, got {code}")

    # E. pas de deny -> INERT
    rec, code = run_check(str(ws), 15.0, settings_override=[], user_config_override=user_cfg)
    expect("E non-deny inert", rec, code, "inert")

    # F. serveur qui meurt aussitot -> DEAF
    (ws / ".mcp.json").write_text(json.dumps(
        {"mcpServers": {"jupyter-papermill": mcp_entry(dead)}}), encoding="utf-8")
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"], user_config_override={})
    expect("F serveur mort", rec, code, "deaf")

    # G. deny dans la carte mais autre outil non-deny present -> inert quand meme
    rec, code = run_check(str(ws), 15.0, settings_override=["AskUserQuestion"], user_config_override={})
    expect("G autre deny seul", rec, code, "inert")

    # --- Decisions user consignees (#5365) : le finding, son statut et l'exit
    # ne bougent pas ; seule l'action demandee change quand la question est deja
    # repondue pour CE siege (cle : machine + nom du workspace + outil).

    def decision(machine, workspace=None):
        return {"machine": machine, "workspace": workspace or ws.name, "tool": "NotebookEdit",
                "answer": "no", "decided_on": "2026-01-01", "question": "Q-SELFTEST"}

    def report_text(records):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            report(records, False)
        return out.getvalue()

    def notebook(records):
        return [r for r in records if r["tool"] == "NotebookEdit"][0]

    here = platform.node()

    # C3. aucune decision -> conduite d'origine : [ACTION] ... ouvrir une entree registre
    (ws / ".mcp.json").unlink()
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"], user_config_override={},
                          decisions=[])
    expect("C3 sans decision, conduite d'origine", rec, code, "missing-config")
    text = report_text(rec)
    if "[ACTION]" not in text or "ouvrir une entree registre" not in text or "[DECIDED]" in text:
        failures.append(f"C3: rapport attendu [ACTION] + demande d'entree registre: {text!r}")

    # H. decision consignee pour ce siege -> meme finding, meme exit, [DECIDED] au lieu de [ACTION]
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"], user_config_override={},
                          decisions=[decision(here)])
    expect("H decision consignee pour ce siege", rec, code, "missing-config")
    text = report_text(rec)
    if notebook(rec).get("decision", {}).get("question") != "Q-SELFTEST":
        failures.append("H: la decision consignee n'est pas portee par le finding")
    if "[FINDINGS] 1 deny-sans-repli: NotebookEdit (DENY-WITHOUT-FALLBACK)" not in text:
        failures.append(f"H: le finding doit rester un finding: {text!r}")
    if "[DECIDED]" not in text or "[ACTION]" in text:
        failures.append(f"H: rapport attendu [DECIDED] sans [ACTION]: {text!r}")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        report(rec, True)
    if json.loads(out.getvalue())[0].get("decision", {}).get("question") != "Q-SELFTEST":
        failures.append("H: la decision manque de la sortie --json")

    # H2. la decision porte sur l'outil, pas sur un statut : finding DEAF + decision -> idem
    (ws / ".mcp.json").write_text(json.dumps(
        {"mcpServers": {"jupyter-papermill": mcp_entry(dead)}}), encoding="utf-8")
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"], user_config_override={},
                          decisions=[decision(here)])
    expect("H2 decision consignee, finding deaf", rec, code, "deaf")
    text = report_text(rec)
    if "[DECIDED]" not in text or "[ACTION]" in text:
        failures.append(f"H2: rapport attendu [DECIDED] sans [ACTION]: {text!r}")

    # I. decision d'un autre siege, ou d'un autre workspace de ce siege -> ignoree
    (ws / ".mcp.json").unlink()
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"], user_config_override={},
                          decisions=[decision("other-seat"), decision(here, "other-workspace")])
    expect("I decision d'un autre siege ou workspace", rec, code, "missing-config")
    text = report_text(rec)
    if notebook(rec).get("decision") or "[DECIDED]" in text or "[ACTION]" not in text:
        failures.append(f"I: une decision etrangere ne doit pas s'appliquer: {text!r}")

    # J. fichier de decisions illisible -> aucune decision appliquee, [WARN]
    # rapporte, conduite par defaut (demander) : on ne remplace pas une demande
    # d'arbitrage par un silence.
    bad = tmp / "decisions_bad.json"
    bad.write_text('{"decisions": [', encoding="utf-8")
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"], user_config_override={},
                          decisions=bad)
    expect("J fichier de decisions illisible", rec, code, "missing-config")
    text = report_text(rec)
    if "[WARN] fichier de decisions" not in text or "[DECIDED]" in text or "[ACTION]" not in text:
        failures.append(f"J: fichier illisible attendu [WARN] + conduite par defaut: {text!r}")

    # K. entree de forme inattendue -> ignoree et signalee ; les entrees valides s'appliquent
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"], user_config_override={},
                          decisions=[{"machine": here}, decision(here)])
    expect("K entree de forme inattendue ignoree", rec, code, "missing-config")
    text = report_text(rec)
    if "entree #1" not in text or "[DECIDED]" not in text:
        failures.append(f"K: entree invalide attendue signalee, entree valide attendue appliquee: {text!r}")

    # L. fichier de decisions absent -> conduite d'origine, sans avertissement
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"], user_config_override={},
                          decisions=tmp / "decisions_absent.json")
    expect("L fichier de decisions absent", rec, code, "missing-config")
    text = report_text(rec)
    if "[WARN]" in text or "[DECIDED]" in text or "[ACTION]" not in text:
        failures.append(f"L: fichier absent attendu conduite d'origine sans [WARN]: {text!r}")

    # Zero notebook : chaque repertoire exclu est teste individuellement.
    (ws / "test.ipynb").unlink()
    excluded = [ws / ".git", ws / "node_modules", ws / ".tmp", ws / ".claude" / "worktrees"]
    for directory in excluded:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "ignored.ipynb").write_text("{}", encoding="utf-8")
        rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"],
                              user_config_override={}, decisions=[])
        expect(f"zero notebook, exclusion {directory.name}", rec, code, "not-required")
        text = report_text(rec)
        if f"0 .ipynb sous {ws}" not in text or "[ACTION]" in text:
            failures.append(f"zero: compte ou rapport incorrect: {text!r}")
        (directory / "ignored.ipynb").unlink()
        directory.rmdir()
    (ws / ".claude").rmdir()
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"],
                          user_config_override={}, decisions=[decision(here)])
    expect("zero notebook avec decision", rec, code, "not-required")
    if notebook(rec).get("decision") or "[DECIDED]" in report_text(rec):
        failures.append("zero: NOT-REQUIRED doit primer sur la decision")
    (ws / "test.ipynb").write_text("{}", encoding="utf-8")
    rec, code = run_check(str(ws), 15.0, settings_override=["NotebookEdit"],
                          user_config_override={}, decisions=[])
    expect("un notebook sans config", rec, code, "missing-config")
    if "[ACTION]" not in report_text(rec) or ">=1 .ipynb" not in report_text(rec):
        failures.append("un notebook: action ou compte absent")
    (ws / "test.ipynb").unlink()

    # Parcours en echec (rx#5508 revue P2) : un chemin absent n'est jamais zero
    # notebook. Sans onerror, os.walk rend zero fichier et ce cas lirait NOT-REQUIRED/0.
    absent = tmp / "absent_ws"
    rec, code = run_check(str(absent), 15.0, settings_override=["NotebookEdit"],
                          user_config_override={}, decisions=[])
    expect("parcours en echec (chemin absent)", rec, code, "unmeasured")
    text = report_text(rec)
    if "[UNMEASURED]" not in text or "NOT-REQUIRED" in text or "[ACTION]" in text:
        failures.append(f"parcours en echec: rapport attendu UNMEASURED sans action: {text!r}")
    if absent.exists():
        failures.append("parcours en echec: la sonde a cree le chemin absent")

    # M. --workspace attend un chemin : un nom sans separateur, qui ne designe
    # aucun dossier, est refuse avant toute mesure (#5920).
    name_error = workspace_arg_error("no-such-workspace-5920")
    if name_error is None or "attendu : un chemin" not in name_error:
        failures.append(f"M: un nom de workspace sans separateur doit etre refuse: {name_error!r}")
    if workspace_arg_error(str(ws)) is not None:
        failures.append("M: un dossier existant doit etre accepte")
    if workspace_arg_error("sub/dir") is not None:
        failures.append("M: un chemin relatif avec separateur doit etre accepte")

    # N. un besoin non mesure ne se resume jamais par [CLEAN] : le lecteur ne
    # doit pas voir un siege propre quand le parcours a echec (#5920).
    unmeasured_records = [{"tool": "NotebookEdit", "mcp_server": "jupyter-papermill",
                            "rule": "harnais-tightening.md", "workspace": str(ws),
                            "status": "unmeasured", "detail": "parcours en echec"}]
    text = report_text(unmeasured_records)
    if "[CLEAN]" in text or "[INCOMPLETE]" not in text or "[FINDINGS]" in text:
        failures.append(f"N: un besoin non mesure ne doit pas se resume par [CLEAN]: {text!r}")

    user_home = real_home

    # Cleanup : fichiers nommes, pas de rmtree sauvage.
    for name in ("stA.json", "fake_mcp_server.py", "dead_server.py", "decisions_bad.json"):
        (tmp / name).unlink(missing_ok=True)
    (ws / ".mcp.json").unlink(missing_ok=True)
    ws.rmdir()
    try:
        tmp.rmdir()
    except OSError:
        pass

    if failures:
        print("[SELFTEST] FAIL")
        for f in failures:
            print(f"  {f}")
        return EXIT_ERROR
    print("[SELFTEST] PASS (30 scenarios: zero/exclusions/decision/one/walk-failure/workspace-path/"
          "unmeasured-summary plus ok/flag-ignore/missing/spec/disable-seat/"
          "disable-other-form/foreign-disable/local-other-form/denied-mcp-servers-cut/"
          "denied-entry-unreadable/denied-settings-unreadable/inert/dead/other-deny/"
          "no-decision/decision/decision-deaf/decision-other-seat/decisions-unreadable/"
          "decision-entry-invalid/decisions-absent)")
    return EXIT_CLEAN


def main():
    parser = argparse.ArgumentParser(
        description="Detection deny-sans-repli au demarrage — handshake, pas drapeau (#4340)")
    parser.add_argument("--workspace", default=os.getcwd(),
                        help="chemin du workspace a sonder (defaut: cwd)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                        help=f"deadline handshake en secondes (defaut {DEFAULT_TIMEOUT:.0f})")
    parser.add_argument("--json", action="store_true", help="sortie machine-readable")
    parser.add_argument("--selftest", action="store_true", help="validation sur fixtures synthetiques")
    args = parser.parse_args()

    if args.selftest:
        return selftest()

    arg_error = workspace_arg_error(args.workspace)
    if arg_error:
        print(f"[ERROR] {arg_error}")
        return EXIT_ERROR

    try:
        records, exit_code = run_check(os.path.abspath(args.workspace), args.timeout)
    except Exception as exc:  # noqa: BLE001 - instrument fail-closed
        print(f"[ERROR] {exc}")
        return EXIT_ERROR

    report(records, args.json)
    return exit_code


if __name__ == "__main__":
    # #5993: a cp1252 console/pipe cannot encode non-ASCII in ensure_ascii=False
    # JSON (e.g. U+21D2); force UTF-8 here, at CLI entry only, so importing
    # this module leaves the caller's streams untouched.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
