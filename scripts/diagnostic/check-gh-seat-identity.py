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
              portent leur ACTIVITE)                        helper CoursIA)
  ACTIVITE -- son robot a-t-il ouvert une PR sur le depot   GET /repos/.../pulls
              dans la fenetre (7 j par defaut) ?             (liste, du plus recent)
  IDENTITE -- ce siege est-il connecte sous SON compte ?   GET /user  (siege local)
              (sous un jeton d'App, /user repond 403 : `--identity`)

Un siege est PRET quand un CANAL d'ecriture est mesure sur chaque depot :
les droits de son compte, l'activite de son robot (App ou compte) dans la
fenetre, ou l'installation de son App (siege local). La decision du 23/12 --
plus aucun compte n'est cree -- vaut pour le VERDICT : un compte absent ne
produit plus `geste-user`.

Les droits se lisent UNE fois par depot (drapeaux `permissions` explicites de
chaque collaborateur), pas une fois par siege. L'ACTIVITE se lit elle aussi
UNE fois par depot (une liste de PR, du plus recent, arretee des que la page
ne contient plus rien de la fenetre). Cout : 2 appels collaborateurs
+ 1 a 2 pages de PR par depot + 1 par siege + 1 identite + 1 sonde
d'installation au siege local (8 sur un siege seul, 20 en mode flotte sur
9 sieges) — a reserver au coordinateur, pas a chaque lane a chaque cycle.

Sur demande, le quota de l'identite qui a servi les appels est lu dans les
EN-TETES des reponses elles-memes (X-RateLimit-*) — jamais dans
`gh api rate_limit`, qui rend une seule cellule, parfois differente de celle
qui sert la requete suivante (docs/harness/reference/github-cli.md, #4150).

Codes de sortie, fail-closed (meme discipline que les autres organes : un
instrument qui ne peut pas mesurer ne declare jamais « tout vert ») :

  0 -- chaque siege mesure a un CANAL d'ecriture sur chaque depot (droits du
       compte, activite de son robot dans la fenetre, ou installation de son
       App au siege local), ou n'a ni compte ni activite -- aucun geste du
       user n'est attendu pour lui (decision du 23/12) ; le siege local --
       s'il fait partie des sieges mesures -- est connecte sous SA propre
       identite (compte ou App) (`--seat <autre>` ne mesure pas l'identite ;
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

  pret        -- un canal d'ecriture est mesure sur chaque depot ; le siege
                 local peut basculer (ou l'a fait) sous son identite
  geste-user  -- le compte EXISTE mais n'a pas les droits sur un depot et
                 aucun autre canal ne le couvre : les droits doivent etre
                 donnes. Un compte ABSENT ne produit plus ce verdict
  hors-canal  -- le compte est absent (plus aucun compte n'est cree depuis le
                 23/12) et AUCUN CANAL n'a ete mesure dans la fenetre sur un
                 depot : aucun geste du user n'est attendu de ce siege. Ce
                 verdict n'echoue pas l'organe
  lane        -- (siege local) canal mesure partout, mais identite active
                 differente : c'est a la lane de se connecter sous son identite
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
    sieges portent leur ACTIVITE : l'installation d'une App ne se lit que
    depuis le siege qui porte son jeton. `non-mesure` couvre aussi l'absence
    de helper ou de jeton au siege local — un trou, pas un etat ; `illisible`
    reste un echec de la sonde (helper present, reponse non nulle).
  - la sonde ne lit qu'une page (`per_page=100`) de
    `installation/repositories` : une App installee sur plus de 100 depots
    verrait les depots au-dela de la page 1 comptes absents.
  - l'ACTIVITE est un PROXY, pas une preuve d'ecriture : elle compte les PR
    ouvertes dans la fenetre (`--activity-days`, 7 j par defaut) par le robot
    du siege. Un siege qui ecrit seulement en commentaire ou en issue n'a
    aucune PR : il est `hors-canal` (aucun geste du user attendu), pas
    `geste-user`. L'installation de l'App, elle, ne se mesure qu'au siege
    local ; pour les autres sieges, la liste des PR est le seul fait lisible
    depuis ici.
  - une ACTIVITE non mesuree ne vaut pas une activite nulle : `--no-activity`
    lit la colonne `non-mesure` et ne donne AUCUN siege un verdict qui passe
    (exit 1) ; de meme, si le plafond de pages (`MAX_ACTIVITY_PAGES`) est
    atteint alors que la fenetre est encore ouverte, la liste est INCOMPLETE :
    la mesure echoue (`illisible`), elle ne rend pas un compte partiel qui
    resemble a une absence d'activite.
  - l'identite active est celle du harnais qui lance l'organe (celle qu'un
    `gh` sans `GH_TOKEN` explicite utilise) ; sur un siege qui pose plusieurs
    identites elle depend donc de la session. Elle ne se mesure que sur le
    siege local (nomme par COMPUTERNAME, sinon par le premier label du nom
    d'hote) : en mode flotte les autres sieges portent `n/a`. Elle est
    comparée au COMPTE du siege et a son APP (`<slug>[bot]`) : une lane sous
    la sienne est `propre`.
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

#: Window of the App activity measure: a PR opened by the seat's robot counts
#: as a writing channel. Seven days is the window the coordinator asked for
#: (#4150, 29/12/2026); `--activity-days` moves it.
APP_ACTIVITY_DAYS = 7
#: Safety net: the activity listing pages down from the newest PR; a fleet
#: repository has thousands of PRs, but the window closes after a few pages.
#: Reaching the cap while the window is still open means the listing is
#: INCOMPLETE: the measure fails (`illisible`), it is never a partial answer
#: that would look like "no activity" (review ai-01, 29/12/2026).
MAX_ACTIVITY_PAGES = 10

#: The App of each seat, written out (fail-closed): a seat absent from this
#: table has no App and is measured on its account channel only. The slug is
#: the App's name; GitHub writes the author of its PR as `<slug>[bot]`.
#: The coordinator seat carries two Apps: `coursia-lane-ai-01` (the worker
#: pilot, installed on CoursIA only) and `coursia-coord-ai01` (the voice of
#: the coordinator, installed on our three repositories -- #4150, 22/12).
SEAT_APP_SLUGS = {
    "myia-ai-01": "coursia-coord-ai01",
    "myia-po-2023": "coursia-lane-po-2023",
    "myia-po-2024": "coursia-lane-po-2024",
    "myia-po-2025": "coursia-lane-po-2025",
    "myia-po-2026": "coursia-lane-po-2026",
    "myia-po-2027": "coursia-lane-po-2027",
    "myia-po-2028": "coursia-lane-po-2028",
    "myia-web1": "coursia-lane-web1",
    "myia-web2": "coursia-lane-web2",
}

GH_UNRUNNABLE = -1
_STATUS_RE = re.compile(r"^HTTP/\S+\s+(\d{3})")

EXIT_READY = 0
EXIT_ACTION = 1
EXIT_UNMEASURABLE = 2

VERDICT_PRET = "pret"
VERDICT_GESTE_USER = "geste-user"
VERDICT_HORS_CANAL = "hors-canal"
VERDICT_LANE = "lane"
VERDICT_ILLISIBLE = "illisible"

ACCOUNT_EXISTS = "existe"
ACCOUNT_ABSENT = "absent"
UNREADABLE = "illisible"
APP_IGNORED = "ignore"
APP_NOT_MEASURED = "non-mesure"
APP_NOT_ASSIGNED = "sans-app"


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


def measure_pr_activity(repos, days, now):
    """PR authors per repository over the last ``days`` days.

    Returns ``{repo_lower: {login_lower: count}}`` — the writing activity of
    every identity, App bots included — or ``None`` when a listing could not
    be read: an unreadable activity is a failed measurement, never "no
    activity". The list is paged from the newest PR downwards and stops as
    soon as a page holds nothing newer than the window, so the cost follows
    the window, not the history of the repository (REST, bucket core).
    """
    cutoff = now - datetime.timedelta(days=days)
    activity = {}
    for repo in repos:
        authors = {}
        page = 1
        while True:
            status, _, body = gh_api(
                "repos/%s/pulls?state=all&sort=created&direction=desc&per_page=%d&page=%d"
                % (repo, PER_PAGE, page)
            )
            if status != 200:
                return None
            try:
                items = json.loads(body)
            except ValueError:
                return None
            if not isinstance(items, list):
                return None
            oldest = None
            for item in items:
                created = item.get("created_at")
                if not created:
                    continue
                try:
                    moment = datetime.datetime.strptime(
                        created, "%Y-%m-%dT%H:%M:%SZ"
                    ).replace(tzinfo=datetime.timezone.utc)
                except ValueError:
                    return None
                if oldest is None or moment < oldest:
                    oldest = moment
                if moment < cutoff:
                    continue
                login = (item.get("user") or {}).get("login")
                if login:
                    key = str(login).lower()
                    authors[key] = authors.get(key, 0) + 1
            if not items or oldest is None or oldest < cutoff:
                break
            page += 1
            if page > MAX_ACTIVITY_PAGES:
                # The cap is reached while the window is still open: the
                # listing is incomplete, so the measurement FAILED. A partial
                # answer would read as "no activity" and turn an unknown
                # channel into a `hors-canal` seat (review ai-01, 29/12).
                return None
        activity[repo.lower()] = authors
    return activity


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


def measure_seat(seat, holders, app_cell, app_repos=None, activity=None,
                 activity_readable=True, app_slug=None, app_activity=True,
                 installed_repos=None):
    """Measure one seat against the write channels of each repository.

    ``holders`` maps a repository to the logins holding `push`/`admin` on it
    (``None`` when the list could not be read). A channel is measured per
    repository: the rights of the seat's account, the activity of its robot
    (App bot or account) inside the window, or the installation of its App
    (local seat only — the installation of another seat's App is not
    readable from here).
    """
    account, headers = measure_account(seat)
    rights = 0
    unreadable = 0
    for allowed in holders.values():
        if allowed is None:
            unreadable += 1
        elif seat.lower() in allowed:
            rights += 1
    droits = UNREADABLE if unreadable else "%d/%d" % (rights, len(holders))
    app_logins = set()
    if app_slug:
        app_logins = {app_slug.lower(), ("%s[bot]" % app_slug).lower()}
    installed = {name.lower() for name in (installed_repos or [])}
    channels = {}
    for repo, allowed in holders.items():
        names = []
        if allowed is not None and seat.lower() in allowed:
            names.append("compte")
        counts = (activity or {}).get(repo.lower()) or {}
        if counts.get(seat.lower()):
            names.append("compte-actif")
        if app_activity and any(counts.get(login) for login in app_logins):
            names.append("app-actif")
        if repo.lower() in installed:
            names.append("app-installee")
        channels[repo] = names
    ready = sorted(repo for repo, names in channels.items() if names)
    not_ready = sorted(repo for repo, names in channels.items() if not names)
    return {
        "seat": seat,
        "compte": account,
        "droits": droits,
        "app": app_cell,
        "appRepos": app_repos,
        "appLogin": app_slug,
        "activityReadable": activity_readable,
        "channels": channels,
        "readyRepos": ready,
        "notReadyRepos": not_ready,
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


def identity_is_own(seat_row, identity_login):
    """The active identity belongs to the seat: its account or its App.

    GitHub writes the author of an App's PR as ``<slug>[bot]``; both forms
    are accepted, and so is the seat's own account login.
    """
    if not identity_login:
        return False
    identity = identity_login.lower()
    candidates = {seat_row["seat"].lower()}
    slug = seat_row.get("appLogin")
    if slug:
        candidates.add(slug.lower())
        candidates.add(("%s[bot]" % slug).lower())
    return identity in candidates


def seat_verdict(seat_row, identity_login=None):
    """``pret`` / ``geste-user`` / ``hors-canal`` / ``lane`` / ``illisible``
    (see module doc)."""
    # Any unreadable column is a failed measurement (module doc, exit 1),
    # the App probe and the activity listing included: a probe that ran and
    # failed is not "non-mesure", and a seat whose column is unreadable is
    # not "pret".
    if (seat_row["compte"] == UNREADABLE or seat_row["droits"] == UNREADABLE
            or seat_row.get("app") == UNREADABLE
            or not seat_row.get("activityReadable", True)):
        return VERDICT_ILLISIBLE
    if seat_row.get("notReadyRepos"):
        # No channel on at least one repository. An EXISTING account that
        # lacks the rights still asks for a gesture (grant them); an ABSENT
        # account no longer does (decision of 23/12: no account is created):
        # that seat simply does not write there.
        if seat_row["accountExists"]:
            return VERDICT_GESTE_USER
        return VERDICT_HORS_CANAL
    if identity_login is not None and not identity_is_own(seat_row, identity_login):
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
    for verdict in (VERDICT_PRET, VERDICT_GESTE_USER, VERDICT_HORS_CANAL,
                    VERDICT_LANE, VERDICT_ILLISIBLE):
        seats = counts.get(verdict, [])
        part = "%d %s" % (len(seats), verdict)
        if seats and verdict != VERDICT_PRET:
            part += " (%s)" % ", ".join(seats)
        parts.append(part)
    return "%s : %s" % (parts[0], ", ".join(parts[1:]))


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def parse_now(value):
    """The measurement time as an aware UTC datetime.

    ``--now`` freezes it (tests); an unreadable value falls back on the
    clock rather than failing: the timestamp is a label, the measurements
    are the fact.
    """
    if not value:
        return datetime.datetime.now(datetime.timezone.utc)
    try:
        moment = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return datetime.datetime.now(datetime.timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    return moment


def remote_app_cell(activity, activity_readable, app_slug, repos,
                    activity_measured=True):
    """The App column of a seat whose App cannot be probed from here.

    The installation of another seat's App is not readable (it needs that
    seat's token): what IS readable is its robot's activity — the PRs it
    opened inside the window. ``non-mesure`` when the activity was not
    measured at all (``--no-activity``: nothing was read, so nothing may be
    concluded), ``illisible`` when the listing was attempted and failed,
    ``sans-app`` when the seat has no App in the table.
    """
    if not activity_measured:
        return APP_NOT_MEASURED
    if not activity_readable:
        return UNREADABLE
    if not app_slug:
        return APP_NOT_ASSIGNED
    logins = {app_slug.lower(), ("%s[bot]" % app_slug).lower()}
    active = 0
    for repo in repos:
        counts = (activity or {}).get(repo.lower()) or {}
        if any(counts.get(login) for login in logins):
            active += 1
    return "actif:%d/%d" % (active, len(repos))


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
    parser.add_argument("--activity-days", type=int, default=APP_ACTIVITY_DAYS,
                        help="fenetre d'activite des robots, en jours "
                             "(defaut : %d)" % APP_ACTIVITY_DAYS)
    parser.add_argument("--no-activity", action="store_true",
                        help="ne pas lire les PR ouvertes (fenetre d'activite "
                             "desactivee)")
    parser.add_argument("--probe", action="store_true",
                        help="lire aussi la cellule GraphQL (1 point)")
    parser.add_argument("--identity", default=None,
                        help="identite active declaree (un jeton d'App ne peut "
                             "pas appeler /user : 403 'Resource not accessible "
                             "by integration' -- declarez-la alors)")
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

    identity = (args.identity or "").strip() or gh_identity()
    if identity is None:
        print("error: cannot resolve the gh identity "
              "(gh absent or not authenticated; under an App token /user "
              "answers 403 -- declare it with --identity)", file=sys.stderr)
        return EXIT_UNMEASURABLE

    local_measured = local_seat in seats
    if not local_measured:
        # Code 0 only vouches for the local seat's identity when that seat is
        # measured; a host name outside the roster must not pass silently for a
        # checked identity (#5123 review, second pass).
        print("note: the local seat %r is not among the measured seats: no "
              "identity was compared (IDENTITE n/a for every seat)" % local_seat,
              file=sys.stderr)

    holders = {repo: write_holders(repo) for repo in repos}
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
    if args.no_activity:
        # Nothing was read: the App column is `non-mesure` and no seat gets a
        # passing verdict -- an unknown channel is not an absent one
        # (review ai-01, 29/12/2026).
        activity, activity_readable, activity_measured = {}, False, False
        print("note: the PR activity was not measured (--no-activity): the App "
              "column reads non-mesure and no seat gets a passing verdict",
              file=sys.stderr)
    else:
        activity = measure_pr_activity(
            repos, args.activity_days, parse_now(args.now)
        )
        activity_measured = True
        activity_readable = activity is not None
        if not activity_readable:
            activity = {}
            print("note: the PR listing could not be read: the App activity "
                  "column is unreadable for every seat", file=sys.stderr)
    rows = []
    for seat in seats:
        is_local = bool(local_seat) and seat == local_seat
        app_slug = SEAT_APP_SLUGS.get(seat)
        if not with_app:
            app_cell, app_repos = APP_IGNORED, None
        elif is_local:
            app_cell, app_repos = local_app_cell, local_app_repos
        else:
            app_cell = remote_app_cell(
                activity, activity_readable, app_slug, repos,
                activity_measured=activity_measured,
            )
            app_repos = None
        row = measure_seat(
            seat, holders, app_cell, app_repos,
            activity=activity,
            activity_readable=activity_readable,
            app_slug=app_slug,
            app_activity=with_app,
            installed_repos=app_repos if is_local else None,
        )
        row["identite"] = "n/a"
        if is_local:
            row["identite"] = (
                "propre" if identity_is_own(row, identity) else "partagee"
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
    # A seat without any channel is not a pending gesture (decision of
    # 23/12: no account is created anymore): it is a seat that does not
    # write there. It does not fail the organ, but it is named in the
    # summary — a silent green would hide a broken App.
    ready = all(row["verdict"] in (VERDICT_PRET, VERDICT_HORS_CANAL)
                for row in rows)
    payload = {
        "measuredAt": measured_at,
        "identity": identity,
        "localSeat": local_seat,
        "localSeatMeasured": local_measured,
        "repos": repos,
        "activityDays": args.activity_days,
        "activityMeasured": activity_measured,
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
    # #5993: a cp1252 console/pipe cannot encode non-ASCII in ensure_ascii=False
    # JSON (e.g. U+21D2); force UTF-8 here, at CLI entry only, so importing
    # this module leaves the caller's streams untouched.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
