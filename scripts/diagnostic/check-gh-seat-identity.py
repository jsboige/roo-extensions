#!/usr/bin/env python3
"""check-gh-seat-identity.py — etat mesure de l'option (b) de #4150 (RX181).

Decision user du 01/12/2026 (option b) : « un compte GitHub par machine ». Le
quota est par COMPTE, pas par jeton : les six sieges qui signent encore sous
`jsboige` partagent donc le seau 5000/h et l'epuisent pour toute la flotte
(14/11, 19/11, 26/11). Rendre l'etat mesurable evite de refaire a la main la
meme boucle d'API (faite le 03/12 par po-2028, puis le 04/12 par ai-01).

Pour chaque siege, l'instrument mesure en REST seul (0 point GraphQL) :

  COMPTE   -- le compte GitHub du siege existe-t-il ?      GET /users/{login}
  DROITS   -- a-t-il `push` ou `admin` sur les depots ?    GET /repos/.../collaborators
  APP      -- l'App du siege est-elle installee sur les    GET /installation/repositories
              depots exiges ? (siege LOCAL seulement, sous  le jeton d'App du siege
              le jeton de SON App ; les autres sieges       (gh_seat_config.py run,
              portent `non-mesure`)                          helper CoursIA)
  IDENTITE -- ce siege est-il connecte sous SON compte ?   GET /user  (siege local)

Les droits se lisent UNE fois par depot (drapeaux `permissions` explicites de
chaque collaborateur), pas une fois par siege. Cout : 2 appels collaborateurs
+ 1 par siege + 1 identite + 1 sonde d'installation au siege local (5 sur un
siege seul, 13 en mode flotte sur 9 sieges) — a reserver au coordinateur, pas
a chaque lane a chaque cycle.

Sur demande, le quota de l'identite qui a servi les appels est lu dans les
EN-TETES des reponses elles-memes (X-RateLimit-*) — jamais dans
`gh api rate_limit`, qui rend une seule cellule, parfois differente de celle
qui sert la requete suivante (docs/harness/reference/github-cli.md, #4150).

Codes de sortie, fail-closed (meme discipline que les autres organes : un
instrument qui ne peut pas mesurer ne declare jamais « tout vert ») :

  0 -- chaque siege mesure a son propre compte, avec droits d'ecriture sur
       les depots, et le siege local -- s'il fait partie des sieges mesures --
       est connecte sous ce compte (`--seat <autre>` ne mesure pas l'identite ;
       quand le siege local n'est pas parmi les sieges mesures -- nom d'hote
       hors roster, poste renomme --, aucune identite n'est comparee : l'organe
       le dit sur stderr et dans le JSON, `localSeatMeasured: false`)
  1 -- mesure faite, au moins un siege n'est pas pret (un geste user ou lane
       reste) — y compris une colonne illisible
  2 -- l'instrument ne peut pas mesurer (gh absent ou non authentifie,
       manifeste illisible, roster vide, siege local sans nom : ni
       COMPUTERNAME ni nom d'hote -- sans lui, la promesse du code 0 sur
       l'identite locale serait inverifiable)

Verdict par siege :

  pret        -- compte + droits ; le siege local peut basculer (ou l'a fait)
  geste-user  -- compte absent ou droits manquants : la decision n'est pas
                 encore executee pour ce siege
  lane        -- (siege local) compte et droits la, mais identite active
                 differente : c'est a la lane de se connecter sous son compte
  illisible   -- une colonne n'a pas pu etre lue (pas de reponse, ou
                 403/429/5xx) : echec de mesure, pas un etat

Limites (mesurees le 04/12/2026, `jsboige` comme identite) :

  - `GET /users/{login}` repond 404 pour un compte suspendu ou signale
    comme spam autant que pour un compte jamais cree : 404 veut dire « pas
    utilisable comme identite », pas « jamais cree ».
  - `GET /apps/{slug}` repond 404 pour une App PRIVEE (mesure du 22/12/2026 :
    404 pour les 9 slugs `coursia-lane-*` alors que `coursia-lane-po-2024`
    agit sur le depot) et `GET /user/installations` exige un jeton d'App (403
    sous un jeton de compte) : la colonne APP ne pose plus cette question.
    Le siege local se mesure avec le jeton de SON App — helper de siege
    CoursIA, `gh_seat_config.py run -- gh api installation/repositories`
    (recette : docs/harness/reference/gh-seat-app-recipe.md ; chemin par
    `--seat-config`, env `GH_SEAT_CONFIG`, puis le voisin
    `<parent du depot>/CoursIA/scripts/ci/gh_seat_config.py`). Les autres
    sieges portent `non-mesure` : personne ne lit l'installation d'une App
    depuis un autre siege. `non-mesure` couvre aussi l'absence de helper ou
    de jeton au siege local — un trou, pas un etat ; `illisible` reste un
    echec de la sonde (helper present, reponse non nulle).
  - la sonde ne lit qu'une page (`per_page=100`) de
    `installation/repositories` : une App installee sur plus de 100 depots
    verrait les depots au-dela de la page 1 comptes absents.
  - l'identite active est celle du harnais qui lance l'organe (celle qu'un
    `gh` sans `GH_TOKEN` explicite utilise) ; sur un siege qui pose plusieurs
    identites elle depend donc de la session. Elle ne se mesure que sur le
    siege local (nomme par COMPUTERNAME, sinon par le premier label du nom
    d'hote) : en mode flotte les autres sieges portent `n/a`.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import socket
import subprocess
import sys

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.abspath(os.path.join(_SCRIPT_DIR, "..", ".."))
DEFAULT_MANIFEST = os.path.join(_REPO_ROOT, ".claude", "configs", "fleet-manifest.json")

DEFAULT_REPOS = ("jsboige/roo-extensions", "jsboige/jsboige-mcp-servers")
SEAT_CONFIG_ENV = "GH_SEAT_CONFIG"
SEAT_CONFIG_RELATIVE = os.path.join("CoursIA", "scripts", "ci", "gh_seat_config.py")
PER_PAGE = 100
SEAT_APP_TIMEOUT = 60  # seconds; a wrapper that hangs is an unreadable column, never a hung organ

GH_UNRUNNABLE = -1
_STATUS_RE = re.compile(r"^HTTP/\S+\s+(\d{3})")

EXIT_READY = 0
EXIT_ACTION = 1
EXIT_UNMEASURABLE = 2

VERDICT_PRET = "pret"
VERDICT_GESTE_USER = "geste-user"
VERDICT_LANE = "lane"
VERDICT_ILLISIBLE = "illisible"

ACCOUNT_EXISTS = "existe"
ACCOUNT_ABSENT = "absent"
UNREADABLE = "illisible"
APP_IGNORED = "ignore"
APP_NOT_MEASURED = "non-mesure"


# ---------------------------------------------------------------------------
# gh IO
# ---------------------------------------------------------------------------

def gh_exec(args):
    """The single seam every gh invocation goes through.

    Returns ``(returncode, stdout, stderr)`` instead of raising, so a caller
    can tell a PROVEN 404 from a lookup that never happened. An unrunnable
    `gh` is reported, not raised: an environment failure must never borrow
    the exit code of a measured verdict (same seam as check_issue_claim.py).
    """
    try:
        proc = subprocess.run(
            ["gh", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as err:
        return GH_UNRUNNABLE, "", "gh could not be launched: %s" % err
    return proc.returncode, proc.stdout, proc.stderr


def split_response(out):
    """Split a `gh api -i` answer into ``(status, headers, body)``.

    ``status`` is the HTTP status the server returned, or ``None`` when no
    answer came at all (auth failure, network, `gh` unrunnable). The
    rate-limit headers of THIS response are the authoritative reading of the
    cell that served it.
    """
    status = None
    headers = {}
    body_lines = []
    in_body = False
    for line in out.splitlines():
        if in_body:
            body_lines.append(line)
            continue
        if not line.strip():
            in_body = True
            continue
        if status is None:
            match = _STATUS_RE.match(line.strip())
            if match:
                status = int(match.group(1))
                continue
        key, sep, value = line.partition(":")
        if sep:
            headers[key.strip().lower()] = value.strip()
    return status, headers, "\n".join(body_lines).strip()


def gh_api(path):
    """Run ``gh api -i <path>`` and return ``(status, headers, body)``."""
    code, out, err = gh_exec(["api", "-i", path])
    status, headers, body = split_response(out)
    if status is None and not body:
        body = err.strip()
    return status, headers, body


def gh_identity():
    """The login the calls will be made under, or ``None`` when unknown."""
    code, out, _ = gh_exec(["api", "user", "--jq", ".login"])
    if code != 0:
        return None
    login = out.strip()
    return login or None


def seat_app_exec(helper, args):
    """Run `gh` under the LOCAL seat App through CoursIA's seat wrapper.

    The wrapper (``gh_seat_config.py run -- <cmd>``) mints the installation
    token from the seat's key and puts it in the child's environment only:
    this organ never sees, prints or stores the token. Returns
    ``(returncode, stdout, stderr)``; the wrapper answers 2 when no token
    exists for the seat App (REFUS), `gh`'s own code otherwise. A wrapper
    that does not answer within ``SEAT_APP_TIMEOUT`` seconds is reported as
    unrunnable: the caller reads it as ``illisible``, not as a measured seat.
    """
    try:
        proc = subprocess.run(
            [sys.executable, helper, "run", "--", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=SEAT_APP_TIMEOUT,
        )
    except OSError as err:
        return GH_UNRUNNABLE, "", "seat wrapper could not be launched: %s" % err
    except subprocess.TimeoutExpired:
        return (GH_UNRUNNABLE, "",
                "seat wrapper did not answer within %s s" % SEAT_APP_TIMEOUT)
    return proc.returncode, proc.stdout, proc.stderr


def resolve_seat_config(explicit=None):
    """Path of CoursIA's ``gh_seat_config.py``, or ``None`` when not located.

    Order: ``--seat-config``, then env ``GH_SEAT_CONFIG``, then the sibling
    checkout ``<parent of repo>/CoursIA/scripts/ci/gh_seat_config.py``. A path
    given explicitly (or by env) but missing stays missing — it is never
    silently replaced by the default.
    """
    chosen = (explicit or os.environ.get(SEAT_CONFIG_ENV) or "").strip()
    if chosen:
        return chosen if os.path.isfile(chosen) else None
    sibling = os.path.join(
        os.path.dirname(_REPO_ROOT), SEAT_CONFIG_RELATIVE
    )
    return sibling if os.path.isfile(sibling) else None


# ---------------------------------------------------------------------------
# Per-seat measures
# ---------------------------------------------------------------------------

def measure_account(login):
    """Account existence: ``existe`` / ``absent`` / ``illisible``.

    Returns the label and the headers of the response that answered (the
    quota cell is read from there, at no extra call).
    """
    status, headers, _ = gh_api("users/%s" % login)
    if status == 200:
        return ACCOUNT_EXISTS, headers
    if status == 404:
        return ACCOUNT_ABSENT, headers
    return UNREADABLE, headers


def write_holders(repo):
    """Logins holding ``push`` or ``admin`` on ``repo`` (lower-cased).

    Read once per repository from the explicit permission flags of each
    collaborator — not from the `permission=` filter, whose "at least"
    semantics are not asserted here. Returns ``None`` when the list could
    not be read: an unreadable list is a failed measurement, never "nobody".
    """
    holders = set()
    page = 1
    while True:
        status, _, body = gh_api(
            "repos/%s/collaborators?per_page=%d&page=%d" % (repo, PER_PAGE, page)
        )
        if status != 200:
            return None
        try:
            items = json.loads(body)
        except ValueError:
            return None
        if not isinstance(items, list):
            return None
        for item in items:
            if not isinstance(item, dict):
                return None
            login = item.get("login")
            permissions = item.get("permissions") or {}
            if login and (permissions.get("push") or permissions.get("admin")):
                holders.add(str(login).lower())
        if len(items) < PER_PAGE:
            return holders
        page += 1


def measure_app_installation(helper, repos):
    """Local seat App installation: ``(cell, listed)``.

    Runs ``gh api installation/repositories?per_page=100 --jq ...`` under the
    seat's own installation token (via the CoursIA wrapper). There is no
    fallback to ``GET /apps/{slug}``: a private App answers 404 there, so that
    call never proves absence (measured 22/12/2026). ``non-mesure`` when no
    helper or no token exists on this seat — a gap, not a state;
    ``illisible`` when the probe ran and failed.
    """
    if helper is None:
        return APP_NOT_MEASURED, None
    code, out, _ = seat_app_exec(
        helper,
        ["gh", "api", "installation/repositories?per_page=%d" % PER_PAGE,
         "--jq", ".repositories[].full_name"],
    )
    if code == 2:
        # CoursIA wrapper REFUS: no installation token for the seat App.
        return APP_NOT_MEASURED, None
    if code != 0:
        return UNREADABLE, None
    listed = sorted({line.strip() for line in out.splitlines() if line.strip()})
    listed_lower = {name.lower() for name in listed}
    wanted = {repo.lower() for repo in repos}
    return "installe:%d/%d" % (len(wanted & listed_lower), len(wanted)), listed


def measure_seat(seat, holders, app_cell, app_repos=None):
    """Measure one seat against the write holders of each repository."""
    account, headers = measure_account(seat)
    rights = 0
    unreadable = 0
    for allowed in holders:
        if allowed is None:
            unreadable += 1
        elif seat.lower() in allowed:
            rights += 1
    droits = UNREADABLE if unreadable else "%d/%d" % (rights, len(holders))
    return {
        "seat": seat,
        "compte": account,
        "droits": droits,
        "app": app_cell,
        "appRepos": app_repos,
        "accountExists": account == ACCOUNT_EXISTS,
        "rightsCount": rights,
        "rightsTotal": len(holders),
        "coreCell": cell_from_headers(headers),
    }


def resolve_local_seat():
    """The local seat's name, lower-cased: COMPUTERNAME (Windows), else the
    first label of the host name (Linux, WSL, CI runners). None when neither
    names anything."""
    name = (os.environ.get("COMPUTERNAME") or "").strip()
    if not name:
        try:
            name = socket.gethostname().strip().split(".")[0]
        except OSError:
            name = ""
    return name.lower() or None


def seat_verdict(seat_row, identity_login=None):
    """``pret`` / ``geste-user`` / ``lane`` / ``illisible`` (see module doc)."""
    # Any unreadable column is a failed measurement (module doc, exit 1),
    # the App probe included: a probe that ran and failed is not "non-mesure",
    # and a seat whose App probe is unreadable is not "pret".
    if (seat_row["compte"] == UNREADABLE or seat_row["droits"] == UNREADABLE
            or seat_row.get("app") == UNREADABLE):
        return VERDICT_ILLISIBLE
    if not seat_row["accountExists"] or seat_row["rightsCount"] < seat_row["rightsTotal"]:
        return VERDICT_GESTE_USER
    if identity_login is not None and identity_login.lower() != seat_row["seat"].lower():
        return VERDICT_LANE
    return VERDICT_PRET


# ---------------------------------------------------------------------------
# Quota (headers of the responses that served the calls)
# ---------------------------------------------------------------------------

def cell_from_headers(headers):
    """Extract a rate-limit cell from response headers, or ``None``."""
    if not headers:
        return None
    headers = {str(key).lower(): value for key, value in headers.items()}
    if "x-ratelimit-resource" not in headers:
        return None
    try:
        limit = int(headers["x-ratelimit-limit"])
        remaining = int(headers["x-ratelimit-remaining"])
        used = int(headers["x-ratelimit-used"])
    except (KeyError, ValueError):
        return None
    try:
        reset = int(headers["x-ratelimit-reset"])
    except (KeyError, ValueError):
        reset = None
    return {
        "resource": headers["x-ratelimit-resource"],
        "limit": limit,
        "remaining": remaining,
        "used": used,
        "reset": reset,
        "resetIso": _iso_from_epoch(reset),
    }


def _iso_from_epoch(epoch):
    if epoch is None:
        return None
    return datetime.datetime.fromtimestamp(
        epoch, datetime.timezone.utc
    ).strftime("%Y-%m-%dT%H:%M:%SZ")


def probe_graphql():
    """Minimal GraphQL probe — 1 point — read from its own response headers."""
    code, out, err = gh_exec(
        ["api", "graphql", "-i", "-f", "query={viewer{login}}"]
    )
    if code == GH_UNRUNNABLE:
        return None
    status, headers, _ = split_response(out)
    if status is None:
        return None
    cell = cell_from_headers(headers)
    if cell is None:
        return None
    cell["probeStatus"] = status
    cell["probeError"] = err.strip() if status != 200 else ""
    return cell


# ---------------------------------------------------------------------------
# Roster
# ---------------------------------------------------------------------------

def load_roster(manifest_path, machines_arg):
    """Ordered machine ids of the fleet (manifest unless overridden).

    Returns ``None`` when no roster could be built: a view of zero machines
    is not a measurement, and main() turns that into exit 2.
    """
    if machines_arg:
        roster = [m.strip().lower() for m in machines_arg.split(",") if m.strip()]
    else:
        try:
            with open(manifest_path, "r", encoding="utf-8-sig") as handle:
                manifest = json.load(handle)
        except (OSError, ValueError) as exc:
            print(
                "error: cannot read fleet manifest %r: %s "
                "(pass --machines or --manifest)" % (manifest_path, exc),
                file=sys.stderr,
            )
            return None
        machines = manifest.get("machines")
        if isinstance(machines, dict):
            roster = [str(name).lower() for name in machines.keys()]
        elif isinstance(machines, list):
            roster = [
                str(item.get("id") or item.get("machine") or "").lower()
                for item in machines
                if isinstance(item, dict)
            ]
        else:
            roster = []
    seen = set()
    ordered = []
    for name in roster:
        if name and name not in seen:
            seen.add(name)
            ordered.append(name)
    if not ordered:
        print("error: empty roster (manifest has no machines and no --machines)",
              file=sys.stderr)
        return None
    return ordered


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def render_table(rows):
    """One line per seat: the measured facts and the verdict."""
    header = "%-16s %-9s %-9s %-12s %-10s %s" % (
        "SEAT", "COMPTE", "DROITS", "APP", "IDENTITE", "VERDICT"
    )
    lines = [header, "-" * len(header)]
    for row in rows:
        lines.append("%-16s %-9s %-9s %-12s %-10s %s" % (
            row["seat"], row["compte"], row["droits"], row["app"],
            row["identite"], row["verdict"],
        ))
    return "\n".join(lines)


def render_cells(cells):
    lines = []
    for cell in cells:
        if cell:
            lines.append(
                "  %-8s remaining %d/%d  used %d  reset %s"
                % (cell["resource"], cell["remaining"], cell["limit"],
                   cell["used"], cell["resetIso"] or "?")
            )
    return "\n".join(lines)


def render_summary(rows):
    counts = {}
    for row in rows:
        counts.setdefault(row["verdict"], []).append(row["seat"])
    parts = ["%d sieges" % len(rows)]
    for verdict in (VERDICT_PRET, VERDICT_GESTE_USER, VERDICT_LANE, VERDICT_ILLISIBLE):
        seats = counts.get(verdict, [])
        part = "%d %s" % (len(seats), verdict)
        if seats and verdict != VERDICT_PRET:
            part += " (%s)" % ", ".join(seats)
        parts.append(part)
    return "%s : %s" % (parts[0], ", ".join(parts[1:]))


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        description="Etat de l'option (b) de #4150 : un compte (ou un seau) par siege."
    )
    parser.add_argument("--seat", default=None,
                        help="siege mesure (defaut : le siege local)")
    parser.add_argument("--fleet", action="store_true",
                        help="mesurer tous les sieges du manifeste")
    parser.add_argument("--machines", default=None,
                        help="roster explicite, separe par des virgules")
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST)
    parser.add_argument("--repos", default=",".join(DEFAULT_REPOS),
                        help="depots ou le droit d'ecriture est exige")
    parser.add_argument("--seat-config", default=None,
                        help="chemin de gh_seat_config.py (defaut : env %s, puis "
                             "<parent du depot>/CoursIA/scripts/ci/gh_seat_config.py)"
                             % SEAT_CONFIG_ENV)
    parser.add_argument("--no-app", action="store_true",
                        help="ne pas sonder l'installation de l'App du siege")
    parser.add_argument("--probe", action="store_true",
                        help="lire aussi la cellule GraphQL (1 point)")
    parser.add_argument("--log", default=None,
                        help="ajouter la mesure (une ligne JSON) a ce fichier")
    parser.add_argument("--json", action="store_true",
                        help="sortie machine-readable")
    parser.add_argument("--now", default=None,
                        help="horodatage fige (ISO 8601), pour les tests")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)

    repos = [r.strip() for r in args.repos.split(",") if r.strip()]
    if not repos:
        print("error: --repos is empty", file=sys.stderr)
        return EXIT_UNMEASURABLE

    local_seat = resolve_local_seat()
    if local_seat is None:
        # Code 0 promises the local seat's identity was checked whenever that
        # seat is measured; without a name for it, no mode can keep that
        # promise, so the organ refuses to conclude (#5123 review).
        print("error: cannot resolve the local seat "
              "(COMPUTERNAME and host name are both empty)", file=sys.stderr)
        return EXIT_UNMEASURABLE
    if args.fleet or args.machines:
        seats = load_roster(args.manifest, args.machines)
        if seats is None:
            return EXIT_UNMEASURABLE
    else:
        seats = [((args.seat or local_seat).strip().lower())]
        if not seats[0]:
            print("error: --seat is empty", file=sys.stderr)
            return EXIT_UNMEASURABLE

    identity = gh_identity()
    if identity is None:
        print("error: cannot resolve the gh identity "
              "(gh absent or not authenticated)", file=sys.stderr)
        return EXIT_UNMEASURABLE

    local_measured = local_seat in seats
    if not local_measured:
        # Code 0 only vouches for the local seat's identity when that seat is
        # measured; a host name outside the roster must not pass silently for a
        # checked identity (#5123 review, second pass).
        print("note: the local seat %r is not among the measured seats: no "
              "identity was compared (IDENTITE n/a for every seat)" % local_seat,
              file=sys.stderr)

    holders = [write_holders(repo) for repo in repos]
    with_app = not args.no_app
    local_app_cell, local_app_repos = APP_NOT_MEASURED, None
    if with_app and local_measured:
        helper = resolve_seat_config(args.seat_config)
        if helper is None:
            print("note: seat App probe not measured (gh_seat_config.py not "
                  "found; pass --seat-config or set %s)" % SEAT_CONFIG_ENV,
                  file=sys.stderr)
        else:
            local_app_cell, local_app_repos = measure_app_installation(helper, repos)
    rows = []
    for seat in seats:
        is_local = bool(local_seat) and seat == local_seat
        if not with_app:
            app_cell, app_repos = APP_IGNORED, None
        elif is_local:
            app_cell, app_repos = local_app_cell, local_app_repos
        else:
            app_cell, app_repos = APP_NOT_MEASURED, None
        row = measure_seat(seat, holders, app_cell, app_repos)
        row["identite"] = "n/a"
        if is_local:
            row["identite"] = (
                "propre" if identity.lower() == seat.lower() else "partagee"
            )
        row["verdict"] = seat_verdict(row, identity if is_local else None)
        rows.append(row)

    cells = []
    for row in rows:
        if row["coreCell"] and row["coreCell"]["resource"] == "core":
            cells.append(row["coreCell"])
            break
    for row in rows:
        del row["coreCell"]
    if args.probe:
        cell = probe_graphql()
        if cell:
            cells.append(cell)

    measured_at = args.now or datetime.datetime.now(
        datetime.timezone.utc
    ).strftime("%Y-%m-%dT%H:%M:%SZ")
    ready = all(row["verdict"] == VERDICT_PRET for row in rows)
    payload = {
        "measuredAt": measured_at,
        "identity": identity,
        "localSeat": local_seat,
        "localSeatMeasured": local_measured,
        "repos": repos,
        "seats": rows,
        "cells": cells,
        "verdict": VERDICT_PRET if ready else "action",
    }

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(render_table(rows))
        print("")
        print("mesure sous %s le %s" % (identity, measured_at))
        if cells:
            print("quota (cellules vues dans les en-tetes des reponses) :")
            print(render_cells(cells))
        print(render_summary(rows))

    if args.log:
        try:
            with open(args.log, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except OSError as exc:
            print("error: cannot write the log %r: %s" % (args.log, exc),
                  file=sys.stderr)
            return EXIT_UNMEASURABLE

    return EXIT_READY if ready else EXIT_ACTION


if __name__ == "__main__":
    sys.exit(main())
