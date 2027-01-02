#!/usr/bin/env python3
"""redact-local-traces.py — caviardage en place des traces locales (#5156).

Commande user du 06/12 (arbitrage en bloc, decision transversale n° 1) : pas de
rotation sans fuite avere sur une surface publique ; le menage des traces locales
se fait par CAVIARDAGE — remplacer la valeur par un masque — jamais par
suppression ni chiffrement. Sans organe partage, chaque lane ecrivait son propre
script avec ses propres trous (po-2028 Q18, web2 Q24, ai-01:LivresAgites n° 3).

Principe : la valeur a masquer n'est JAMAIS sur la ligne de commande ni dans la
sortie. Elle vient d'un trousseau (`--secrets-file`, fichier `NOM=VALEUR`) ou de
l'environnement du processus (`--from-env`, le nom seul est tape). Chaque
occurrence devient un masque fixe `[REDACTED:<nom>]` — y compris sous sa forme
echappee JSON (`a\"b`, `\u00e9`) : une trace JSONL la porte la ou la valeur est
`a"b` ou `é` (#5917) — et sous sa forme base64, seule ou au milieu d'un texte
encode. Le secret qu'une valeur PORTE est cherche seul aussi : mot de passe d'un
DSN, parametre d'URL, cle d'un en-tete HTTP (`x-proxy-key: <cle>`).

Contrat :
    - dry-run par defaut : occurrences par fichier + empreinte, aucune ecriture ;
    - `--rehearse DIR` : chaque fichier a caviarder est copie dans DIR, le masque
      y est APPLIQUE, la copie relue a zero ; les cibles sont intactes ;
    - `-Apply` : ecriture atomique sur place (tmp + os.replace), manifeste JSON
      (fichier, occurrences, empreinte avant/apres), relecture verifiant qu'aucune
      occurrence ne reste ; avec `--backup-dir`, sauvegarde de tout AVANT la
      premiere ecriture, chacune verifiee par sha256, et retablissement d'un
      fichier que la relecture laisse a moitie fait (`rolled-back`) ;
    - ne supprime rien, ne chiffre rien, ne retire jamais un enregistrement ;
    - refuse en le disant : binaire, fichier suivi par git, interieur de `.git`,
      fichier de cles vivant (source, pas trace) ou sa sauvegarde de restauration,
      lien symbolique ou jonction, lien physique, fichier trop gros ;
    - au-dela de `--stream-above-mb` (64 Mo par defaut), un fichier est lu, ecrit
      et relu PAR BLOCS : son contenu n'est jamais tenu en memoire, et une trace
      de plusieurs gigaoctets se caviarde sur une machine ordinaire (#6011).

Usage :

    python scripts/security/redact-local-traces.py --secrets-file D:/dev/claudish/.env <cible>...
    python scripts/security/redact-local-traces.py --secrets-file keys.env --names API_KEY_A,TOKEN_B <cible>... -Apply
    python scripts/security/redact-local-traces.py --from-env CLAUDISH_PROXY_KEY <cible>... -Apply --manifest manifest.json
    python scripts/security/redact-local-traces.py --secrets-file keys.env <cible>... --rehearse REH --manifest rehearse.json
    python scripts/security/redact-local-traces.py --secrets-file keys.env <cible>... -Apply --backup-dir BAK

Detail : docs/harness/reference/redact-local-traces.md

Exit codes :
    0 = OK — dry-run, repetition ou -Apply termine sans refus
    1 = configuration — aucune valeur a masquer, trousseau illisible, nom demande
        absent, cible inexistante, valeur contenue dans un masque, manifeste dont
        le chemin ecraserait un fichier de cles ou viserait l'interieur d'un
        `.git` ou un depot nu, `--rehearse` avec `-Apply`, dossier de repetition
        ou de sauvegarde non vide, a cheval sur une cible ou dans un dossier de
        travail git
    2 = erreur d'E/S sur au moins un fichier (les autres sont traites)
    3 = -Apply : au moins une occurrence reste apres reecriture, ou un fichier
        a ete retabli depuis sa sauvegarde
    4 = instrument — exception inattendue (le manifeste dit alors ce qui est etabli :
        `interrupted` = ecrit ou non, non etabli), ou manifeste non ecrit
    5 = au moins une cible refusee
    6 = -Apply : au moins un fichier a ete reecrit sans que la relecture puisse
        etre faite (le masque est pose, la preuve manque) — l'etat du disque est
        connu, la verification reste a faire (#6011)
"""

import argparse
import base64
import codecs
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import traceback
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

TOOL = "redact-local-traces"
SCHEMA = 1
MASK_FORMAT = "[REDACTED:{name}]"
# En dessous, une valeur a trop de chances d'etre un mot commun du corpus.
MIN_SECRET_LEN = 8
DEFAULT_MAX_MB = 64
# Entrees d'un trousseau fichier retenues quand `--names` n'en nomme aucune.
SECRET_LIKE_NAME = re.compile(
    r"(KEY|TOKEN|SECRET|PASS|PWD|CRED|AUTH|BEARER|COOKIE|SIGNING|PRIVATE|CERT)", re.I)
# Noms standard du RSM qui portent un identifiant sans en dire le mot : retenus
# par le filtre par defaut (#5361). Tout autre nom reste du ressort de `--names`.
DEFAULT_SECRET_NAMES = frozenset({"UNIFIED_STORE_PG_URL", "NOTIFICATION_WEBHOOK_URL"})
# Parametres d'URL dont le nom ne dit pas « secret » mais dont la valeur en est un.
URL_SECRET_PARAMS = frozenset({"password", "passwd", "pwd", "secret", "token",
                               "access_token", "api_key", "apikey", "key", "sig", "signature"})
# Une variable d'en-tetes HTTP (`ANTHROPIC_CUSTOM_HEADERS`) : une ligne `Nom: valeur`
# par en-tete, separees par un vrai saut de ligne ou par le `\n` litteral d'un `.env`.
HEADER_LINE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*):(?!//)\s*(\S.*)$")
HEADER_BREAK = re.compile(r"\r\n|\n|\r|\\r\\n|\\n")
AUTH_SCHEME = re.compile(r"^(?:Bearer|Basic|Token|ApiKey)\s+(\S+)$", re.I)
# Hors d'un en-tete nomme, `Bearer` seul : « Basic » et « Token » sont des mots courants.
BARE_BEARER = re.compile(r"^Bearer\s+(\S+)$", re.I)
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")
# Une valeur qui fait plus du quart d'un fichier : le sha256 complet du fichier
# vaut presque celui de la valeur — qui le lit pourrait y confirmer un candidat.
# Seuls 8 hex sont alors publies : de quoi reconnaitre le fichier d'un manifeste
# a l'autre, pas une protection contre qui possede le reste du contenu.
DOMINATION_RATIO = 4
SHORT_FP_HEX = 8

EXIT_OK = 0
EXIT_CONFIG = 1
EXIT_IO = 2
EXIT_REMAINING = 3
EXIT_INSTRUMENT = 4
EXIT_REFUSED = 5
EXIT_UNVERIFIED = 6

# Les fichiers de cles vivants du garde #5047 (meme reconnaissance : nom exact,
# insensible a la casse, deux d'entre eux ancres a leur dossier parent), plus
# quelques configurations de services lues par l'outillage. Ce sont des SOURCES
# lues par des services, pas des traces : les caviarder casserait le service sans
# retirer le secret (retirer un secret vivant = rotation). La SAUVEGARDE d'une
# source de cles (`.env.bak-*`, `.env~`, `.claude.json.backup`) est refusee de
# meme : elle restaure la source, donc elle porte les memes valeurs (#5361).
LIVE_KEY_FILE_NAMES = {".env", ".claude.json", "credentials.json"}
LIVE_KEY_FILE_PREFIX = ".env."
LIVE_KEY_FILE_EXACT = {".mcp.json", "mcp_settings.json", ".credentials.json", ".netrc",
                       "kubeconfig", "secrets.json", "settings.json"}
LIVE_KEY_FILE_BACKUP = re.compile(
    r"(?:~|\.bak(?:[-.].*)?|\.backup(?:[-.].*)?|\.old(?:[-.].*)?|\.orig(?:[-.].*)?"
    r"|\.save(?:[-.].*)?|\.copy(?:[-.].*)?)$", re.I)
LIVE_KEY_FILE_ANCHORED = {("settings.json", ".claude"), ("settings.local.json", ".claude"),
                          ("config.json", ".claudish")}

# Dans un hook ou un wrapper, un GIT_DIR ambiant ferait repondre le depot du
# hook a la place du depot du fichier (garde #3454).
GIT_ENV_STRIPPED = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                    "GIT_COMMON_DIR", "GIT_GRAFT_FILE")
GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
GIT_TIMEOUT = 60

IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003
IO_REPARSE_TAG_SYMLINK = 0xA000000C

UTF8_BOM = b"\xef\xbb\xbf"
UTF16LE_BOM = b"\xff\xfe"
UTF16BE_BOM = b"\xfe\xff"


class Refused(Exception):
    """Cible que l'organe ne traitera pas — le motif est public (jamais de valeur)."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class ConfigError(Exception):
    """Erreur de configuration : exit 1, message public."""


class ReplacedUnfinished(OSError):
    """Le fichier est remplace sur place ; une etape d'APRES le remplacement a
    echoue (le mode d'origine n'a pas ete remis). En conclure « rien ecrit »
    serait faux (#6011) : l'appelant sait que le fichier porte l'ecriture."""


# --- Trousseau : d'ou viennent les valeurs -----------------------------------------


def _unquote(value):
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _hash_forms(value):
    """Formes d'une valeur non citee qui porte `#` : entiere, coupee au premier
    ` #`, coupee au premier `#`. Les chargeurs divergent (bash garde le `#`,
    d'autres coupent) : masquer une seule forme laisserait l'autre en clair."""
    forms = []
    for form in (value, value.split(" #", 1)[0].rstrip(), value.split("#", 1)[0].rstrip()):
        form = _unquote(form)
        if form and form not in forms:
            forms.append(form)
    return forms


def parse_env_file(text, ambiguous=None, derived=None):
    """Lignes `NOM=VALEUR` d'un fichier `.env` -> ([(nom, valeur)], lignes ignorees).

    Accepte `export ` devant le nom et les guillemets apparies (retires, valeur
    prise telle quelle) ; ignore lignes vides et commentaires `#`. Une ligne sans
    `=` ou au nom invalide est comptee, jamais affichee. Une valeur non citee qui
    porte `#` rend une entree par forme (`_hash_forms`) ; son nom est ajoute a
    `ambiguous` quand cette liste est fournie.

    `derived` : liste facultative ; y sont ajoutes les triplets
    `(nom, forme entiere, forme coupee)` d'une valeur non citee qui porte `#`.
    Une forme COUPEE n'est pas une valeur a part entiere : c'est la meme valeur,
    tronquee par le chargeur. Elle ne doit donc pas etre lue comme un secret
    trop court (#5917).
    """
    entries, skipped = [], 0
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export ") and "=" in line:
            line = line[len("export "):].lstrip()
        if "=" not in line:
            skipped += 1
            continue
        name, _, value = line.partition("=")
        name = name.strip()
        value = value.strip()
        if not NAME_RE.match(name):
            skipped += 1
            continue
        if _unquote(value) != value:
            values = [_unquote(value)]
        elif " #" in value and _unquote(value.split(" #", 1)[0].rstrip()) != \
                value.split(" #", 1)[0].rstrip():
            # `NOM="valeur" # note` : la citation tranche, la note est un commentaire.
            values = [_unquote(value.split(" #", 1)[0].rstrip())]
        elif "#" in value:
            values = _hash_forms(value)
            if ambiguous is not None and len(values) > 1:
                ambiguous.append(name)
            if derived is not None:
                whole = values[0]
                derived.extend((name, whole, cut) for cut in values[1:])
        else:
            values = [value]
        entries.extend((name, form) for form in values)
    return entries, skipped


def read_keyring_text(path):
    """Contenu d'un fichier de cles selon son BOM — jamais affiche."""
    raw = Path(path).read_bytes()
    if raw.startswith(UTF8_BOM):
        return raw.decode("utf-8-sig")
    if raw.startswith(UTF16LE_BOM) or raw.startswith(UTF16BE_BOM):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def split_names(raw):
    """`"A, B"` -> ["A", "B"] ; None reste None."""
    if raw is None:
        return None
    names = [part.strip() for part in raw.split(",")]
    for name in names:
        if not NAME_RE.match(name):
            raise ConfigError(f"nom invalide ou vide dans la liste : {raw!r}")
    return names


def offer_secret(secrets, notes, name, value, explicit):
    """Retient une valeur, sauf vide ou trop courte ; une valeur deja retenue sous
    un autre nom n'a qu'un masque. `explicit` : l'operateur a nomme ce secret — le
    refuser est une erreur, pas une note."""
    if not value:
        if explicit:
            raise ConfigError(f"{name} : valeur vide — rien a masquer")
        notes.append(f"{name} : valeur vide, non masquee")
        return
    if len(value) < MIN_SECRET_LEN:
        if explicit:
            raise ConfigError(
                f"{name} : valeur trop courte (< {MIN_SECRET_LEN} caracteres) — un mot "
                "commun du corpus serait caviarde partout")
        notes.append(f"{name} : valeur trop courte (< {MIN_SECRET_LEN}), non masquee")
        return
    for kept_name, kept_value in secrets:
        if kept_value == value:
            if kept_name != name:
                notes.append(f"{name} : meme valeur que {kept_name}, un seul masque")
            return
    secrets.append((name, value))


def url_secret_parts(value):
    """Valeurs secretes DERIVEES d'une URL : le mot de passe d'un DSN
    (`schema://utilisateur:motdepasse@hote/...`) et les parametres dont le nom
    evoque un secret. Une trace peut porter le mot de passe seul : masquer la
    seule URL complete le laisserait en clair (#5361). Forme brute et forme
    URL-decodee ; une valeur qui n'est pas une URL ne rend rien."""
    if "://" not in value:
        return []
    try:
        parts = urlsplit(value)
    except ValueError:
        return []
    raw = []
    if parts.password:
        raw.append(("password", parts.password))
    for key, param in parse_qsl(parts.query, keep_blank_values=False):
        if SECRET_LIKE_NAME.search(key) or key.lower() in URL_SECRET_PARAMS:
            raw.append((key, param))
    derived = []
    for tag, form in raw:
        for candidate in (form, unquote(form)):
            if candidate and (tag, candidate) not in derived:
                derived.append((tag, candidate))
    return derived


def header_secret_parts(value):
    """Valeurs secretes DERIVEES d'en-tetes HTTP : `x-proxy-key: <cle>` rend la cle,
    `Authorization: Bearer <cle>` rend la cle sans son schema, `Bearer <cle>` seul
    aussi. Une trace porte la cle seule bien plus souvent que la variable entiere :
    ne chercher que la variable donnait un faux `[CLEAN]` (#5917). Un en-tete dont
    le nom n'evoque pas un secret (`X-Claudish-Machine`) ne rend rien."""
    derived = []
    for line in HEADER_BREAK.split(value):
        line = line.strip()
        header = HEADER_LINE.match(line)
        if header is None:
            tag, body = "authorization", BARE_BEARER.match(line)
            if body is None:
                continue
        elif SECRET_LIKE_NAME.search(header.group(1)):
            tag, body = header.group(1).lower(), AUTH_SCHEME.match(header.group(2))
        else:
            continue
        part = (tag, body.group(1) if body else header.group(2))
        if part not in derived:
            derived.append(part)
    return derived


def secret_parts(value):
    """Ce qu'une valeur porte de secret en plus d'elle-meme : URL et en-tetes."""
    return url_secret_parts(value) + header_secret_parts(value)


def carries_a_secret(name, value):
    """Une entree au nom muet (`DATABASE_URL`, `CUSTOM_HEADERS`) dont la VALEUR porte
    un secret. Un mot de passe de developpement repete dans sa propre URL
    (`postgres://postgres:postgres@...`), trop court, ou qui figure dans son masque
    (`password`) n'en est pas un : le retenir d'office caviarderait un mot commun
    ou arreterait le geste — `--names` reste la voie pour l'imposer."""
    parts = [item for item in url_secret_parts(value) if value.count(item[1]) <= 1]
    return any(len(part) >= MIN_SECRET_LEN and part not in mask_of(f"{name}[{tag}]")
               for tag, part in parts + header_secret_parts(value))


def offer_with_derived(secrets, notes, name, value, explicit):
    """Retient la valeur nommee, puis les valeurs secretes qu'elle porte (URL,
    en-tetes HTTP). Une derivee est retenue sans etre exigee : trop courte, c'est
    une note, jamais une erreur de configuration."""
    offer_secret(secrets, notes, name, value, explicit)
    for tag, derived in secret_parts(value):
        offer_secret(secrets, notes, f"{name}[{tag}]", derived, explicit=False)


def load_secrets(args):
    """Valeurs a masquer -> ([(nom, valeur)], notes publiques, sources).

    Sans `--names`, un trousseau fichier ne retient que les entrees au nom
    evocateur (KEY, TOKEN, SECRET...), un nom standard connu (DEFAULT_SECRET_NAMES)
    ou une valeur qui porte un secret (mot de passe de DSN, parametre d'URL
    token/password, en-tete HTTP d'authentification) : un `PORT=3000` sinon
    caviarderait le corpus. Avec `--names`, chaque nom demande doit exister.

    Une forme COUPEE d'une valeur non citee qui porte `#` (le chargeur peut
    tronquer la valeur au `#`) et trop courte pour etre masquee seule est dite
    `forme derivee trop courte` — jamais `valeur trop courte`, qui accuserait le
    secret lui-meme, et jamais une erreur : la valeur entiere est masquee.
    """
    secrets, notes, sources = [], [], []
    wanted = split_names(args.names)
    if wanted is not None and not args.secrets_file:
        raise ConfigError("--names exige --secrets-file")
    seen, ambiguous = set(), []
    for raw_path in args.secrets_file or []:
        path = os.path.abspath(os.path.expanduser(raw_path))
        derived = []
        try:
            entries, skipped = parse_env_file(read_keyring_text(path), ambiguous, derived)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise ConfigError(f"trousseau illisible : {path} ({type(exc).__name__})")
        if not entries:
            raise ConfigError(
                f"trousseau sans aucune entree NOM=VALEUR : {path}"
                + (f" ({skipped} ligne(s) ignoree(s))" if skipped else ""))
        if skipped:
            notes.append(f"{path} : {skipped} ligne(s) sans NOM=VALEUR lisible, ignoree(s)")
        sources.append(f"file:{path}")
        cut_of = {(name, cut): whole for name, whole, cut in derived}
        for name, value in entries:
            seen.add(name)
            if wanted is not None and name not in wanted:
                continue
            if wanted is None and not (SECRET_LIKE_NAME.search(name)
                                       or name in DEFAULT_SECRET_NAMES
                                       or carries_a_secret(name, value)):
                notes.append(
                    f"{name} : nom sans KEY/TOKEN/SECRET/PASS/CRED/AUTH et hors noms "
                    "standard, non masquee (--names pour l'imposer)")
                continue
            whole = cut_of.get((name, value))
            if whole is not None and len(value) < MIN_SECRET_LEN:
                # Forme COUPEE d'une valeur qui porte `#` : le chargeur peut
                # tronquer la valeur au `#`. La forme coupee est trop courte pour
                # etre masquee seule — ce n'est PAS un secret trop court : la
                # valeur entiere est masquee, et nommer la variable ne doit pas
                # arreter le geste (#5917).
                if any(kept_value == whole for _, kept_value in secrets):
                    notes.append(f"{name} : forme derivee trop courte (< {MIN_SECRET_LEN}), "
                                 "non masquee — la valeur entiere est masquee")
                else:
                    notes.append(f"{name} : forme derivee trop courte (< {MIN_SECRET_LEN}), "
                                 "non masquee — la valeur entiere n'est pas masquee non plus")
                continue
            offer_with_derived(secrets, notes, name, value, explicit=wanted is not None)
    if wanted is not None:
        absent = [name for name in wanted if name not in seen]
        if absent:
            raise ConfigError("nom demande absent du trousseau : " + ", ".join(absent))
    for name in split_names(args.from_env) or []:
        if name not in os.environ:
            raise ConfigError(f"variable d'environnement absente : {name}")
        sources.append(f"env:{name}")
        offer_with_derived(secrets, notes, name, os.environ[name], explicit=True)
    if not secrets:
        raise ConfigError("aucune valeur a masquer — fournir --secrets-file ou --from-env")
    counts = {}
    for name, _ in secrets:
        counts[name] = counts.get(name, 0) + 1
    for name, count in counts.items():
        if name in ambiguous and count > 1:
            notes.append(f"{name} : valeur non citee contenant `#` — {count} formes masquees "
                         "(entiere, coupee au commentaire) ; citer la valeur leve l'ambiguite")
        elif count > 1:
            notes.append(f"{name} : {count} valeurs distinctes, masquees sous le meme nom")
    return secrets, notes, sources


def mask_of(name):
    return MASK_FORMAT.replace("{name}", name)


def ordered_secrets(secrets):
    """Valeurs les plus longues d'abord : une valeur sous-chaine d'une autre ne
    doit pas decouper le masque de la longue."""
    return sorted(secrets, key=lambda item: (-len(item[1]), item[0], item[1]))


def check_masks(ordered):
    """Une valeur contenue dans un masque serait re-introduite a chaque remplacement."""
    for name, value in ordered:
        for other, _ in ordered:
            if value in mask_of(other):
                raise ConfigError(
                    f"la valeur de {name} figure dans le masque [{other}] — caviardage "
                    "impossible sans re-introduire la valeur")


def json_escaped_forms(value):
    """Formes echappees d'une valeur telles qu'un JSON les ecrit (`a\\"b`, `\\u00e9`) :
    une trace JSONL les porte la ou la valeur est `a"b` ou `é` — le remplacement
    brut ne les voyait pas et sortait `[CLEAN]` (#5917). Un masque ne porte ni
    guillemet ni backslash : le JSON reste valide."""
    forms = []
    for ensure_ascii in (False, True):
        escaped = json.dumps(value, ensure_ascii=ensure_ascii)[1:-1]
        if escaped != value and escaped not in forms:
            forms.append(escaped)
    return forms


def base64_forms(value):
    """Formes base64 d'une valeur, seule ou au milieu d'un texte encode
    (`x-proxy-key: <cle>`, `utilisateur:<mot de passe>`) : trois alignements, selon
    le nombre d'octets qui la precedent modulo 3 (#5917). Chaque forme ne garde que
    les caracteres faits des seuls bits de la valeur ; celui de chaque bord, partage
    avec le voisin, en porte 4 bits au plus. L'ecriture `-_` (URL, JWT) s'ajoute la
    ou elle differe de `+/`."""
    raw = value.encode("utf-8", "surrogatepass")
    forms = []
    for shift in range(3):
        encoded = base64.b64encode(b"\0" * shift + raw).decode("ascii")
        kept = encoded[(shift * 8 + 5) // 6:(shift + len(raw)) * 8 // 6]
        for form in (kept, kept.replace("+", "-").replace("/", "_")):
            if form not in forms:
                forms.append(form)
    return forms


def with_escaped_forms(ordered):
    """Valeurs les plus longues d'abord, formes echappees et formes base64
    comprises : une forme plus longue que la valeur passe avant elle."""
    extended = list(ordered)
    for name, value in ordered:
        for form in json_escaped_forms(value) + base64_forms(value):
            if not any(form == kept for _, kept in extended):
                extended.append((name, form))
    return ordered_secrets(extended)


# --- Sortie : aucune valeur ne traverse ---------------------------------------------


class Outlet:
    """stdout / stderr passes au filet : une valeur qui y paraitrait est masquee
    (un chemin de fichier peut lui-meme porter une valeur)."""

    def __init__(self):
        self.ordered = []

    def scrub(self, text):
        for name, value in self.ordered:
            if value in text:
                text = text.replace(value, mask_of(name))
        return text

    def out(self, line=""):
        sys.stdout.write(self.scrub(line) + "\n")

    def err(self, line=""):
        sys.stderr.write(self.scrub(line) + "\n")


def soften_console():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            # UTF-8 sur tout siege : les lecteurs (tests, workflow, greps) decodent
            # en UTF-8 ; un tube cp1252 ecrivait le tiret cadratin en 0x97.
            reconfigure(encoding="utf-8", errors="replace")


# --- Lecture d'un fichier -----------------------------------------------------------


def sha256_hex(raw):
    return hashlib.sha256(raw).hexdigest()


def is_symlink_or_junction(path):
    """Lien symbolique (fichier ou dossier) ou jonction Windows. Les autres points
    de reanalyse (fichiers cloud OneDrive) ne sont pas des liens."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    return getattr(st, "st_reparse_tag", 0) in (IO_REPARSE_TAG_MOUNT_POINT, IO_REPARSE_TAG_SYMLINK)


def inside_git_dir(path):
    return any(part.lower() == ".git" for part in path.parts)


_BARE_LAYOUT = {}


def inside_bare_repo(path):
    """Un depot nu imbrique dans un arbre de travail (la forme d'un
    `.mathlib-cache`) n'a pas d'entree `.git` : la racine connue de l'arbre
    externe repondait pour lui, selon l'ordre des cibles. Predicat de chemin,
    independant de cet ordre : un ancetre porte HEAD + objects/ + refs/
    (po-2023, rx#5183, constats 1 et 2)."""
    for directory in Path(os.path.abspath(path)).parents:
        key = os.path.normcase(str(directory))
        if key not in _BARE_LAYOUT:
            _BARE_LAYOUT[key] = ((directory / "HEAD").is_file() and (directory / "objects").is_dir()
                                 and (directory / "refs").is_dir())
        if _BARE_LAYOUT[key]:
            return True
    return False


def _is_live_key_name(path, name):
    if name in LIVE_KEY_FILE_NAMES or name in LIVE_KEY_FILE_EXACT:
        return True
    if name.startswith(LIVE_KEY_FILE_PREFIX) or name.endswith(".env"):
        return True
    if re.fullmatch(r"appsettings(?:\..+)?\.json", name):
        return True
    parents = [part.lower() for part in path.parts[:-1]]
    if any(part in {".ssh", ".docker"} for part in parents):
        return True
    return (name, path.parent.name.lower()) in LIVE_KEY_FILE_ANCHORED


def is_live_key_file(path):
    """`.env`, `.env.<profil>`, `.claude.json`, `credentials.json` ou qu'ils soient,
    `<...>/.claude/settings.json`, `<...>/.claudish/config.json` — et la SAUVEGARDE
    d'une telle source (`.env.bak-*`, `.env~`, `.claude.json.backup`) : elle la
    restaure, donc porte les memes valeurs (#5361). Un `.json` sous `~/.claude*`
    n'est refuse que s'il est une de ces sources : plugins, sessions et etats sont
    des traces, traitables."""
    name = path.name.lower()
    stripped = LIVE_KEY_FILE_BACKUP.sub("", name)
    return _is_live_key_name(path, stripped if stripped != name else name)


# Caracteres de controle : C0 (hors tabulation, fin de ligne, retour chariot,
# saut de page, retour arriere, echap), DEL et C1.
_CTRL_RE = re.compile("[\x00-\x07\x0b\x0e-\x1a\x1c-\x1f\x7f-\x9f]")


def _count_controls(text):
    """Nombre de caracteres de controle — un passage C, pas un parcours Python."""
    return len(_CTRL_RE.findall(text))


def _control_ratio(text):
    """Part des caracteres de controle : un texte n'en porte pour ainsi dire pas,
    un binaire si."""
    return _count_controls(text) / len(text) if text else 0.0


def _is_jsonl(path):
    """Une trace `.jsonl` s'ecrit ligne a ligne : un arret brutal de la machine y
    laisse un trou d'octets NUL au milieu d'un texte par ailleurs intact (#5917).
    Ailleurs, un octet NUL reste la marque d'un binaire."""
    return Path(path).suffix.lower() == ".jsonl"


def decode_text(raw, holes=False):
    """bytes -> (texte, encodeur, encodage). Refuse binaire et encodage inconnu :
    sans BOM, un fichier n'est rendu que si decoder puis encoder redonne ses
    octets exacts — il sera reecrit octet pour octet, masques mis a part.
    `holes` (voir `_is_jsonl`) : un octet NUL est admis dans de l'UTF-8 strict,
    sous la meme borne de caracteres de controle que le reste."""
    if raw.startswith(UTF8_BOM):
        return _decode_with_bom(raw[3:], "utf-8", UTF8_BOM)
    if raw.startswith(UTF16LE_BOM) and not raw.startswith(b"\xff\xfe\x00\x00"):
        return _decode_with_bom(raw[2:], "utf-16-le", UTF16LE_BOM)
    if raw.startswith(UTF16BE_BOM):
        return _decode_with_bom(raw[2:], "utf-16-be", UTF16BE_BOM)
    nul = b"\x00" in raw
    if nul and not holes:
        raise Refused("binaire (octet NUL)")
    for codec in ("utf-8",) if nul else ("utf-8", "cp1252", "latin-1"):
        try:
            text = raw.decode(codec)
        except UnicodeDecodeError:
            continue
        if _control_ratio(text) > 0.05:
            raise Refused("binaire (caracteres de controle)")
        if text.encode(codec) != raw:
            raise Refused("encodage non reversible")
        return text, (lambda t, c=codec: t.encode(c)), codec
    raise Refused("binaire (octet NUL)" if nul else "binaire ou encodage inconnu")


def _decode_with_bom(body, codec, bom):
    try:
        text = body.decode(codec)
    except UnicodeDecodeError:
        raise Refused("texte illisible (BOM %s, octets invalides)" % codec)
    if _control_ratio(text) > 0.05:
        raise Refused("binaire (caracteres de controle)")
    return text, (lambda t: bom + t.encode(codec)), codec


def _carries_a_value(raw, codec, ordered):
    """Au moins une valeur est-elle dans les octets ? Une valeur du texte y est
    toujours : ce « non » vaut le zero du texte, cinq fois plus vite des qu'un
    emoji met tout le texte sur quatre octets par caractere."""
    for _, value in ordered:
        try:
            if value.encode(codec) in raw:
                return True
        except UnicodeEncodeError:
            pass  # l'encodage du fichier ne sait pas l'ecrire : elle n'y est pas
    return False


def fingerprint(raw, text, ordered):
    """sha256 du fichier, abrege a 8 hex quand une valeur retenue y fait plus du
    quart du texte (voir DOMINATION_RATIO)."""
    digest = sha256_hex(raw)
    for _, value in ordered:
        if len(value) * DOMINATION_RATIO > len(text) and value in text:
            return digest[:SHORT_FP_HEX], True
    return digest, False


# --- Chemin en flux : un fichier trop gros n'est jamais tenu en memoire ---------------
#
# Le chemin court lit le fichier, le decode, le reecrit, le relit : au pic, le
# fichier, son texte decode, le texte reecrit et le fichier relu. Sur une trace
# de plusieurs gigaoctets, la relecture meurt en MemoryError — et comme
# l'ecriture a deja eu lieu, l'organe annoncait « rien ecrit » sur un fichier
# reellement caviarde (#6011). Le chemin en flux lit par blocs : le pic est
# celui du plus grand bloc, pas celui du fichier.

STREAM_CHUNK_BYTES = 1 << 20
STREAM_DEFAULT_MB = 64

def _bom_of(head):
    """(codec, longueur du BOM, octets du BOM) d'apres les premiers octets."""
    if head.startswith(UTF8_BOM):
        return "utf-8", 3, UTF8_BOM
    if head.startswith(UTF16LE_BOM) and not head.startswith(b"\xff\xfe\x00\x00"):
        return "utf-16-le", 2, UTF16LE_BOM
    if head.startswith(UTF16BE_BOM):
        return "utf-16-be", 2, UTF16BE_BOM
    return None


def _needle_pattern(needles):
    """Une expression pour toutes les valeurs, la plus longue d'abord : une
    valeur qui en contient une autre ne doit pas etre cassee en deux masques.
    Les valeurs identiques partagent un groupe."""
    order, seen = [], set()
    for index, (_, value) in enumerate(needles):
        if value in seen:
            continue
        seen.add(value)
        order.append(index)
    order.sort(key=lambda i: (-len(needles[i][1]), i))
    parts, index_of = [], {}
    for position, index in enumerate(order):
        name = "v%d" % position
        index_of[name] = index
        parts.append("(?P<%s>%s)" % (name, re.escape(needles[index][1])))
    return (re.compile("|".join(parts)) if parts else None), index_of


def _mask_buffer(buf, pattern, index_of, needles, counts, maxlen, final):
    """Masque les occurrences de `buf` et les compte. Renvoie (texte masque,
    reste a reporter). Une occurrence qui commence dans les `maxlen-1` derniers
    caracteres peut ne pas etre complete : elle est reportee au bloc suivant et
    comptee une seule fois, la ou elle se termine — une valeur a cheval sur
    deux blocs est masquee et comptee exactement comme celle qui ne l'est pas.

    L'expression ne tourne que sur un bloc qui porte au moins une valeur : sur un
    bloc propre, la recherche litterale rend le meme zero, vingt fois plus vite."""
    out = []
    last = 0
    boundary = len(buf) if final else len(buf) - (maxlen - 1)
    present = any(needles[index][1] in buf for index in index_of.values())
    for match in pattern.finditer(buf) if present else ():
        if not final and match.start() >= boundary:
            break
        index = index_of[match.lastgroup]
        counts[index] += 1
        out.append(buf[last:match.start()])
        out.append(mask_of(needles[index][0]))
        last = match.end()
    if final:
        out.append(buf[last:])
        return "".join(out), ""
    cut = max(boundary, last)
    out.append(buf[last:cut])
    return "".join(out), buf[cut:]


def _iter_raw_text(path, bom_len, codec):
    """(octets bruts, texte decode) par bloc : l'empreinte porte sur les
    octets, le masquage sur le texte. Un caractere a cheval sur deux blocs est
    rendu entier, comme le ferait `bytes.decode` — le bloc qui le commence est
    rendu avec un texte vide, ses octets comptent quand meme."""
    decoder = codecs.getincrementaldecoder(codec)(errors="strict")
    with open(path, "rb") as fh:
        if bom_len:
            fh.read(bom_len)
        while True:
            block = fh.read(STREAM_CHUNK_BYTES)
            if not block:
                break
            yield block, decoder.decode(block, False)
        tail = decoder.decode(b"", True)
        if tail:
            yield b"", tail


def _stream_pass(path, codec, bom_len, bom_bytes, needles, check_nul=False, one_by_one=False):
    """Un passage de lecture par blocs : empreinte, taille, part de controle,
    occurrences trouvees. Ne tient jamais le fichier entier en memoire.
    Renvoie (sha256, octets, caracteres, controles, compte par valeur).

    `one_by_one` : chaque valeur est cherchee seule, par la recherche litterale
    du chemin court. C'est la mesure de la RELECTURE — elle ne reutilise pas
    l'expression qui a ecrit les masques : le producteur n'est pas son propre
    verificateur."""
    digest = hashlib.sha256()
    size = 0
    if bom_bytes:
        digest.update(bom_bytes)
        size += len(bom_bytes)
    chars = 0
    controls = 0
    counts = [0] * len(needles)
    # une voie = [expression, index des groupes, longueur de la plus grande valeur, report]
    lanes = []
    if one_by_one:
        seen = set()
        for index, (_, value) in enumerate(needles):
            if value not in seen:
                seen.add(value)
                lanes.append([re.compile("(?P<v0>%s)" % re.escape(value)),
                              {"v0": index}, len(value), ""])
    else:
        pattern, index_of = _needle_pattern(needles)
        if pattern is not None:
            lanes.append([pattern, index_of, max(len(value) for _, value in needles), ""])
    for block, text in _iter_raw_text(path, bom_len, codec):
        digest.update(block)
        size += len(block)
        if check_nul and b"\x00" in block:
            raise Refused("binaire (octet NUL)")
        chars += len(text)
        controls += _count_controls(text)
        for lane in lanes:
            _, lane[3] = _mask_buffer(lane[3] + text, lane[0], lane[1], needles, counts, lane[2], False)
    for lane in lanes:
        if lane[3]:
            _mask_buffer(lane[3], lane[0], lane[1], needles, counts, lane[2], True)
    return digest.hexdigest(), size, chars, controls, counts


def _scan_stream(path, needles):
    """Le fichier lu par blocs : ce que le chemin court lit d'un coup.
    Renvoie (codec, bom_len, bom_bytes, sha256, compte par valeur, caracteres)."""
    with open(path, "rb") as fh:
        head = fh.read(4)
    bom = _bom_of(head)
    candidates = [bom] if bom else [(codec, 0, b"") for codec in ("utf-8", "cp1252", "latin-1")]
    holes = _is_jsonl(path)
    for codec, bom_len, bom_bytes in candidates:
        try:
            digest, size, chars, controls, counts = _stream_pass(
                path, codec, bom_len, bom_bytes, needles,
                check_nul=bom is None and not (holes and codec == "utf-8"))
        except UnicodeDecodeError:
            if bom is not None:
                raise Refused("texte illisible (BOM %s, octets invalides)" % codec)
            continue
        if chars and controls / chars > 0.05:
            raise Refused("binaire (caracteres de controle)")
        return codec, bom_len, bom_bytes, digest, counts, chars
    raise Refused("binaire ou encodage inconnu")


def _stream_fingerprint(digest, counts, ordered, chars):
    """Comme `fingerprint`, sans le texte en memoire : la domination se decide
    sur la presence d'une valeur (son compte) et sur la taille du texte."""
    for index, (_, value) in enumerate(ordered):
        if counts[index] and len(value) * DOMINATION_RATIO > chars:
            return digest[:SHORT_FP_HEX], True
    return digest, False


def _sha256_file(path):
    """sha256 d'un fichier lu par blocs — jamais le fichier entier en memoire."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(STREAM_CHUNK_BYTES)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _copy_file(src, dst, mode=None, prefix=".copy-tmp-"):
    """Copie un fichier par blocs, dans un temporaire puis remplacement : la
    copie n'apparait complete qu'a son tour."""
    fd, tmp_name = tempfile.mkstemp(prefix=dst.name + prefix, dir=str(dst.parent))
    try:
        with os.fdopen(fd, "wb") as out, open(src, "rb") as inp:
            while True:
                block = inp.read(STREAM_CHUNK_BYTES)
                if not block:
                    break
                out.write(block)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp_name, str(dst))
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    if mode is not None:
        os.chmod(dst, mode)


def _write_stream(path, plan, tmp_path):
    """Ecrit dans `tmp_path` le fichier caviarde, bloc par bloc. Renvoie
    (sha256 de la source lue, octets ecrits)."""
    codec, bom_len, bom_bytes = plan["codec"], plan["bom_len"], plan["bom"]
    needles = plan["ordered"]
    pattern, index_of = _needle_pattern(needles)
    maxlen = max((len(value) for _, value in needles), default=0)
    counts = [0] * len(needles)
    digest = hashlib.sha256()
    written = 0
    carry = ""
    with open(tmp_path, "wb") as out:
        if bom_bytes:
            out.write(bom_bytes)
            digest.update(bom_bytes)
            written += len(bom_bytes)
        for block, text in _iter_raw_text(path, bom_len, codec):
            digest.update(block)
            masked, carry = _mask_buffer(carry + text, pattern, index_of, needles, counts, maxlen, False)
            data = masked.encode(codec)
            out.write(data)
            written += len(data)
        if carry:
            masked, _ = _mask_buffer(carry, pattern, index_of, needles, counts, maxlen, True)
            data = masked.encode(codec)
            out.write(data)
            written += len(data)
        out.flush()
        os.fsync(out.fileno())
    return digest.hexdigest(), written


def _verify_stream(path, plan):
    """Relit le fichier ecrit et compte ce qu'il reste — chaque valeur cherchee
    seule, comme le chemin court. Renvoie (compte par valeur, sha256, octets,
    caracteres)."""
    codec, bom_len, bom_bytes = plan["codec"], plan["bom_len"], plan["bom"]
    needles = plan["ordered"]
    digest, size, chars, controls, counts = _stream_pass(path, codec, bom_len, bom_bytes,
                                                         needles, one_by_one=True)
    if chars and controls / chars > 0.05:
        raise Refused("binaire (caracteres de controle)")
    return counts, digest, size, chars


# --- Git : refus des fichiers suivis --------------------------------------------------


class GitUnavailable(Exception):
    pass


BARE_REPO_REASON = "depot git nu ou interieur d'un depot sans arbre de travail — reecrire un depot est interdit"


def _git_env():
    env = {k: v for k, v in os.environ.items() if k not in GIT_ENV_STRIPPED}
    env.update(GIT_ENV)
    return env


def _git(*args):
    """Un git appele par l'organe ne pend jamais : au bout de GIT_TIMEOUT secondes
    le refus est explicite (git indisponible), jamais une attente sans fin."""
    if shutil.which("git") is None:
        raise GitUnavailable()
    try:
        proc = subprocess.run(["git", *args], capture_output=True, env=_git_env(),
                              timeout=GIT_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise GitUnavailable()
    if proc.returncode != 0:
        raise GitUnavailable()
    return proc.stdout


def git_toplevel(directory):
    """Racine du depot contenant `directory`, ou None hors depot."""
    if shutil.which("git") is None:
        raise GitUnavailable()
    try:
        proc = subprocess.run(["git", "-C", str(directory), "rev-parse", "--show-toplevel"],
                              capture_output=True, env=_git_env(), timeout=GIT_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise GitUnavailable()
    if proc.returncode != 0:
        # Outside any repository only when no `.git` exists up the tree. The
        # decision never reads git's stderr: its wording is localised (a French
        # git says « n'est un dépôt git »), so a text match would fail closed on
        # every untracked path of a non-English seat.
        if any(os.path.lexists(p / ".git") for p in (Path(directory), *Path(directory).parents)):
            raise GitUnavailable()
        # A bare repository (or a mirror) has no work tree and no `.git` entry,
        # yet it is a repository: refuse on its layout, then on `--git-dir`,
        # which answers where `--show-toplevel` cannot.
        if any((p / "HEAD").is_file() and (p / "objects").is_dir() and (p / "refs").is_dir()
               for p in (Path(directory), *Path(directory).parents)):
            raise Refused(BARE_REPO_REASON)
        try:
            gitdir = subprocess.run(["git", "-C", str(directory), "rev-parse", "--git-dir"],
                                    capture_output=True, env=_git_env(), timeout=GIT_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise GitUnavailable()
        if gitdir.returncode == 0:
            raise Refused(BARE_REPO_REASON)
        return None
    return Path(os.fsdecode(proc.stdout).strip())


def tracked_set(toplevel):
    """Chemins suivis (casse normalisee, POSIX) — un seul appel git par depot."""
    out = _git("-C", str(toplevel), "ls-files", "-z")
    return {os.path.normcase(os.fsdecode(entry).replace("\\", "/"))
            for entry in out.split(b"\0") if entry}


class Tracker:
    """Appartenance a un depot, sans un appel git par dossier : une racine deja
    rencontree sert de nouveau tant qu'aucun `.git` ne separe le dossier d'elle
    (un sous-module en a un : c'est un autre depot)."""

    def __init__(self):
        self._tops = []
        self._by_dir = {}
        self._tracked = {}

    def toplevel_of(self, directory):
        key = os.path.normcase(str(directory))
        if key not in self._by_dir:
            top = self._reuse(Path(directory))
            if top is None:
                top = git_toplevel(directory)
                if top is not None:
                    resolved = top.resolve()
                    if resolved not in self._tops:
                        self._tops.append(resolved)
            self._by_dir[key] = top
        return self._by_dir[key]

    def _reuse(self, directory):
        for top in self._tops:
            if top == directory:
                return top
            if top in directory.parents and not any(
                    os.path.lexists(p / ".git") for p in (directory, *directory.parents)
                    if top in p.parents):
                return top
        return None

    def reason_if_tracked(self, path):
        top = self.toplevel_of(path.parent)
        if top is None:
            return None
        top_resolved = Path(top).resolve()
        top_key = os.path.normcase(str(top_resolved))
        if top_key not in self._tracked:
            self._tracked[top_key] = tracked_set(top_resolved)
        tracked = self._tracked[top_key]
        rel = os.path.relpath(str(path.resolve()), str(top_resolved)).replace("\\", "/")
        if os.path.normcase(rel) in tracked:
            return "fichier suivi par git (versionne)"
        # Un gitlink (sous-module) est une entree de l'index du parent : tout
        # fichier sous son dossier est versionne, meme si l'index du parent ne
        # le liste pas.
        parts = rel.split("/")
        for depth in range(1, len(parts)):
            if os.path.normcase("/".join(parts[:depth])) in tracked:
                return "fichier sous un sous-module suivi par git (versionne)"
        return None


# --- Parcours et traitement ----------------------------------------------------------


def resolve_targets(raw_paths):
    targets, missing = [], []
    for raw in raw_paths:
        path = Path(os.path.abspath(os.path.expanduser(raw)))
        if os.path.lexists(path):
            targets.append(path)
        else:
            missing.append(str(path))
    return targets, missing


def iter_targets(targets):
    """(chemin, nature, motif) pour chaque cible : les dossiers sont parcourus en
    ordre determine ; `.git` et les liens ne sont jamais traverses — ils sont
    rendus comme refus, le manifeste dit ce qui n'a pas ete regarde."""
    for target in targets:
        if is_symlink_or_junction(target):
            yield target, "dir", "cible lien symbolique ou jonction — non traverse"
            continue
        if not target.is_dir():
            yield target, "file", None
            continue
        unreadable = []

        def on_error(err, _unreadable=unreadable):
            _unreadable.append((Path(err.filename), type(err).__name__))

        for root, dirs, files in os.walk(target, followlinks=False, onerror=on_error):
            kept = []
            for name in sorted(dirs):
                full = Path(os.path.join(root, name))
                if name.lower() == ".git":
                    yield full, "dir", "dossier .git — non traverse"
                elif is_symlink_or_junction(full):
                    yield full, "dir", "dossier lien symbolique ou jonction — non traverse"
                else:
                    kept.append(name)
            dirs[:] = kept
            for name in sorted(files):
                yield Path(os.path.join(root, name)), "file", None
        for path, err in unreadable:
            yield path, "dir", f"dossier illisible ({err}) — non traverse"


def new_entry(path, kind):
    return {
        "path": str(path),
        "kind": kind,
        "status": None,
        "reason": None,
        "encoding": None,
        "bytes_before": None,
        "bytes_after": None,
        "sha256_before": None,
        "sha256_after": None,
        "fingerprint_shortened": False,
        "occurrences": {},
        "occurrences_total": 0,
        "remaining": 0,
        "rolled_back": False,
        "restored_ok": None,
        "backup": None,
        "rehearsal": None,
        "written": False,
        "verified": False,
    }


def plan_file(path, kind, skip, ordered, tracker, max_bytes, keyring_paths, stream_bytes=0):
    """Une cible -> (entree de manifeste, plan d'ecriture ou None). Le plan porte
    de quoi ecrire sans relire ; il n'existe que pour un `would-redact` — en
    -Apply comme en dry-run, ou la repetition l'applique a une copie. Rien ne
    remonte : un refus est un statut `refused`, une erreur d'E/S un statut
    `error`. Au-dela de `stream_bytes`, le fichier est lu par blocs : son
    contenu n'est jamais tenu en memoire."""
    entry = new_entry(path, kind)
    if skip:
        entry["status"], entry["reason"] = "refused", skip
        return entry, None
    try:
        if is_symlink_or_junction(path):
            raise Refused("lien symbolique ou jonction — ecrire ciblerait la cible")
        st = os.stat(path)
        if not stat.S_ISREG(st.st_mode):
            raise Refused("pas un fichier regulier")
        if inside_git_dir(path):
            raise Refused("interieur de .git — reecrire un depot est interdit")
        if inside_bare_repo(path):
            raise Refused(BARE_REPO_REASON)
        if is_live_key_file(path):
            raise Refused("fichier de cles vivant (source lue par un service, pas une "
                          "trace) — retirer un secret vivant = rotation")
        if any(os.path.samefile(path, kp) for kp in keyring_paths):
            raise Refused("fichier trousseau source — il porte les valeurs a masquer")
        if st.st_nlink > 1:
            raise Refused(f"lien physique ({st.st_nlink} noms) — reecrire laisserait "
                          "l'autre nom porter la valeur")
        if st.st_size > max_bytes:
            raise Refused(f"trop gros ({st.st_size} octets > borne {max_bytes})")
        try:
            reason = tracker.reason_if_tracked(path)
        except GitUnavailable:
            raise Refused("git indisponible — suivi versionnel non verifiable")
        if reason:
            raise Refused(reason)
        streaming = bool(stream_bytes and st.st_size > stream_bytes)
        raw = None if streaming else path.read_bytes()
    except Refused as exc:
        entry["status"], entry["reason"] = "refused", exc.reason
        return entry, None
    except OSError as exc:
        entry["status"], entry["reason"] = "error", type(exc).__name__
        return entry, None

    if streaming:
        return _plan_file_stream(path, entry, ordered, st)

    entry["bytes_before"] = len(raw)
    try:
        text, encode, codec = decode_text(raw, _is_jsonl(path))
    except Refused as exc:
        # Pas d'empreinte : le contenu n'a pas pu etre lu, on ne sait pas s'il
        # est domine par une valeur.
        entry["status"], entry["reason"] = "refused", exc.reason
        return entry, None
    entry["encoding"] = codec

    new_text = text
    for name, value in ordered if _carries_a_value(raw, codec, ordered) else ():
        count = new_text.count(value)
        if count:
            # plusieurs formes d'un meme nom (hash, JSON) s'additionnent
            entry["occurrences"][name] = entry["occurrences"].get(name, 0) + count
            new_text = new_text.replace(value, mask_of(name))
    entry["occurrences_total"] = sum(entry["occurrences"].values())
    entry["sha256_before"], entry["fingerprint_shortened"] = fingerprint(raw, text, ordered)

    if not entry["occurrences_total"]:
        entry["status"] = "clean"
        return entry, None
    entry["status"] = "would-redact"
    sha_full = sha256_hex(raw)
    plan = {"raw": raw, "new_text": new_text, "encode": encode, "ordered": ordered,
            "mode": stat.S_IMODE(st.st_mode), "sha_full": sha_full,
            "expected": (st.st_size, st.st_mtime_ns, sha_full)}
    return entry, plan


def _plan_file_stream(path, entry, ordered, st):
    """Un fichier trop gros pour etre tenu en memoire : le plan porte le chemin
    par flux (codec, BOM, empreinte) au lieu du contenu. Le fichier n'est lu
    que par blocs, et chaque lecture est refaite a l'identique au moment de
    l'ecriture."""
    entry["bytes_before"] = st.st_size  # avant la lecture : un refus garde la taille
    try:
        codec, bom_len, bom_bytes, digest, counts, chars = _scan_stream(path, ordered)
    except Refused as exc:
        entry["status"], entry["reason"] = "refused", exc.reason
        return entry, None
    except OSError as exc:
        entry["status"], entry["reason"] = "error", type(exc).__name__
        return entry, None
    entry["encoding"] = codec
    for index, (name, _) in enumerate(ordered):
        if counts[index]:
            entry["occurrences"][name] = entry["occurrences"].get(name, 0) + counts[index]
    entry["occurrences_total"] = sum(entry["occurrences"].values())
    entry["sha256_before"], entry["fingerprint_shortened"] = _stream_fingerprint(
        digest, counts, ordered, chars)
    if not entry["occurrences_total"]:
        entry["status"] = "clean"
        return entry, None
    entry["status"] = "would-redact"
    plan = {"stream": True, "codec": codec, "bom_len": bom_len, "bom": bom_bytes,
            "ordered": ordered, "mode": stat.S_IMODE(st.st_mode), "sha_full": digest,
            "expected": (st.st_size, st.st_mtime_ns, digest)}
    return entry, plan


def _mark_unverified(entry, exc):
    """L'ecriture est faite, la relecture n'a pas pu l'etre : l'etat du disque
    est connu (le masque y est), la preuve ne l'est pas. Le dire vaut mieux
    qu'un exit qui dirait « rien ecrit » sur un fichier reellement caviarde
    (#6011). Les occurrences restantes ne sont PAS mesurees : aucune n'est
    declaree disparue — le total trouve est porte, comme pour une relecture
    refusee."""
    entry["status"] = "written-unverified"
    entry["written"] = True
    entry["verified"] = False
    entry["remaining"] = entry["occurrences_total"]
    entry["reason"] = (f"relecture impossible ({type(exc).__name__}) — le fichier porte le "
                       "masque, la preuve (sha256 apres) manque")


def commit_file(entry, plan, backup_dir=None):
    """Ecrit le plan, relit. Une occurrence restante est `remaining` — et, avec
    une sauvegarde verifiee, le fichier est retabli (`rolled-back`) : un geste a
    moitie fait ne reste pas sur place quand on sait le defaire."""
    if plan.get("stream"):
        return commit_file_stream(entry, plan, backup_dir)
    path = Path(entry["path"])
    note = None
    try:
        write_bytes_atomically(path, plan["encode"](plan["new_text"]), plan["mode"],
                               expected=plan["expected"])
    except ReplacedUnfinished as exc:
        # le fichier est remplace ; seul le mode d'origine n'a pas ete remis —
        # dit, et la relecture suit comme pour les autres.
        note = str(exc)
    except OSError as exc:
        # rien n'a ete remplace : le fichier porte encore ses octets d'origine.
        entry["status"], entry["reason"] = "error", type(exc).__name__
        return
    except Exception as exc:
        entry["status"], entry["reason"] = "error", type(exc).__name__
        return
    try:
        after = path.read_bytes()
    except Exception as exc:
        # le fichier vient d'etre remplace : la relecture n'a pas pu etre faite,
        # quelle qu'en soit la cause — une erreur d'E/S comprise (un autre
        # processus tient le fichier). L'ecriture, elle, a eu lieu : un `error`
        # dirait « rien ecrit » (#6011).
        _mark_unverified(entry, exc)
        return
    entry["bytes_after"] = len(after)
    try:
        after_text, _, _ = decode_text(after, _is_jsonl(path))
    except Refused:
        remaining = entry["occurrences_total"]
    except Exception as exc:
        _mark_unverified(entry, exc)
        return
    else:
        try:
            remaining = sum(after_text.count(value) for _, value in plan["ordered"])
            entry["sha256_after"], _ = fingerprint(after, after_text, plan["ordered"])
        except Exception as exc:
            _mark_unverified(entry, exc)
            return
    entry["remaining"] = remaining
    entry["written"] = True
    entry["verified"] = True
    if remaining == 0:
        entry["status"], entry["reason"] = "redacted", note
        return
    if backup_dir is None or not entry["backup"]:
        entry["status"], entry["reason"] = "remaining", note
        return
    entry["rolled_back"] = True
    try:
        restored = (backup_dir / entry["backup"]).read_bytes()
        write_bytes_atomically(path, restored, plan["mode"], prefix=".rollback-tmp-")
        entry["restored_ok"] = sha256_hex(path.read_bytes()) == plan["sha_full"]
    except OSError as exc:
        entry["restored_ok"] = False
        entry["reason"] = (f"retablissement echoue ({type(exc).__name__}) — sauvegarde : "
                           f"{entry['backup']}")
    entry["status"] = "rolled-back"
    if entry["restored_ok"]:
        # Le fichier retrouve ses octets d'origine : l'empreinte et la taille
        # apres decrivent le fichier retabli, pas la reecriture ecartee.
        entry["remaining"] = entry["occurrences_total"]
        entry["bytes_after"] = len(restored)
        entry["sha256_after"] = (entry["sha256_before"] if entry["fingerprint_shortened"]
                                 else plan["sha_full"])


def commit_file_stream(entry, plan, backup_dir=None):
    """Ecrit le fichier par blocs, puis le relit par blocs. Le pic est celui du
    plus grand bloc, pas celui du fichier : c'est ce qui permet de caviarder
    une trace de plusieurs gigaoctets sur une machine ordinaire. Meme reponse
    qu'ailleurs : une occurrence restante est `remaining`, et avec une
    sauvegarde verifiee le fichier est retabli (`rolled-back`)."""
    path = Path(entry["path"])
    tmp = None
    replaced = False
    try:
        fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".redact-tmp-", dir=str(path.parent))
        os.close(fd)
        tmp = Path(tmp_name)
        digest, written = _write_stream(path, plan, tmp)
        current = path.stat()
        if (current.st_size, current.st_mtime_ns, digest) != plan["expected"]:
            raise OSError("fichier modifie pendant le caviardage")
        os.replace(str(tmp), str(path))
        replaced = True
        tmp = None
    except OSError as exc:
        if not replaced:
            if tmp is not None:
                try:
                    os.unlink(str(tmp))
                except OSError:
                    pass
            entry["status"], entry["reason"] = "error", type(exc).__name__
            return
        _mark_unverified(entry, exc)
        return
    except Exception as exc:
        if not replaced:
            if tmp is not None:
                try:
                    os.unlink(str(tmp))
                except OSError:
                    pass
            entry["status"], entry["reason"] = "error", type(exc).__name__
            return
        _mark_unverified(entry, exc)
        return
    note = None
    if plan["mode"] is not None:
        try:
            os.chmod(path, plan["mode"])
        except OSError as exc:
            # le fichier est remplace ; seul le mode d'origine n'a pas ete remis
            note = f"fichier remplace, mode d'origine non remis ({type(exc).__name__})"
    entry["bytes_after"] = written
    try:
        counts, digest_after, size, chars = _verify_stream(path, plan)
    except Refused:
        remaining = entry["occurrences_total"]
    except Exception as exc:
        _mark_unverified(entry, exc)
        return
    else:
        # taille et empreinte sont celles du fichier RELU, pas celles qu'on croit
        # avoir ecrites : un ecrivain concurrent a pu suivre le remplacement.
        entry["bytes_after"] = size
        remaining = sum(counts)
        entry["sha256_after"], _ = _stream_fingerprint(digest_after, counts, plan["ordered"], chars)
    entry["remaining"] = remaining
    entry["written"] = True
    entry["verified"] = True
    if remaining == 0:
        entry["status"], entry["reason"] = "redacted", note
        return
    if backup_dir is None or not entry["backup"]:
        entry["status"], entry["reason"] = "remaining", note
        return
    entry["rolled_back"] = True
    backup = backup_dir / entry["backup"]
    try:
        _copy_file(backup, path, plan["mode"], prefix=".rollback-tmp-")
        entry["restored_ok"] = _sha256_file(path) == plan["sha_full"]
    except OSError as exc:
        entry["restored_ok"] = False
        entry["reason"] = (f"retablissement echoue ({type(exc).__name__}) — sauvegarde : "
                           f"{entry['backup']}")
    entry["status"] = "rolled-back"
    if entry["restored_ok"]:
        entry["remaining"] = entry["occurrences_total"]
        # la taille decrit le fichier retabli (celui du plan), pas la reecriture ecartee
        entry["bytes_after"] = plan["expected"][0]
        entry["sha256_after"] = (entry["sha256_before"] if entry["fingerprint_shortened"]
                                 else plan["sha_full"])


def process_file(path, kind, skip, ordered, tracker, max_bytes, apply, keyring_paths,
                stream_bytes=0):
    """Le chemin court d'un seul fichier (appel direct, tests) : plan puis ecriture."""
    entry, plan = plan_file(path, kind, skip, ordered, tracker, max_bytes, keyring_paths,
                            stream_bytes)
    if plan is not None and apply:
        commit_file(entry, plan)
    return entry


def write_bytes_atomically(path, data, mode=None, prefix=".redact-tmp-", expected=None):
    """Fichier temporaire dans le meme dossier + fsync + os.replace ; le
    temporaire est retire sur echec. Il ne contient que le texte caviarde : un
    processus tue en plein geste ne laisse pas la valeur. Le mode d'origine est
    remis APRES le remplacement : un temporaire en lecture seule ne se retrouve
    pas sous Windows (il ne se supprime pas)."""
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + prefix, dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if expected is not None:
            current = path.stat()
            if (current.st_size, current.st_mtime_ns, _sha256_file(path)) != expected:
                raise OSError("fichier modifie pendant le caviardage")
        os.replace(tmp_name, str(path))
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    if mode is not None:
        try:
            os.chmod(path, mode)
        except OSError as exc:
            raise ReplacedUnfinished(
                f"fichier remplace, mode d'origine non remis ({type(exc).__name__})") from exc


def normkey(path):
    return os.path.normcase(os.path.abspath(str(path)))


def _overlap(a, b):
    a, b = normkey(a), normkey(b)
    return (a == b or a in {normkey(p) for p in Path(b).parents}
            or b in {normkey(p) for p in Path(a).parents})


def check_side_dir(raw_dir, targets, what):
    """Un dossier lateral (repetition, sauvegarde) recoit des COPIES qui portent
    les valeurs : il doit etre vide ou absent, hors de toute cible (une cible qui
    le contient serait rescanner, ses copies caviardees par un passage suivant),
    et hors de tout dossier de travail git — un `git add -A` y embarquerait les
    valeurs."""
    side = Path(os.path.abspath(os.path.expanduser(str(raw_dir))))
    if side.exists():
        if not side.is_dir():
            raise ConfigError(f"{what} : {side} n'est pas un dossier")
        if any(side.iterdir()):
            raise ConfigError(f"{what} : {side} n'est pas vide — un passage, un dossier")
        if is_symlink_or_junction(side):
            raise ConfigError(f"{what} : {side} est un lien symbolique ou une jonction")
    for target in targets:
        if _overlap(side, target):
            raise ConfigError(f"{what} : {side} chevauche une cible ({target})")
    if inside_git_dir(side) or inside_bare_repo(side):
        raise ConfigError(f"{what} : {side} est a l'interieur d'un depot git — interdit")
    # `git -C` echoue sur un dossier absent, et le refus accusait git : le premier
    # parent existant repond pour le meme depot.
    existing = next((p for p in (side, *side.parents) if p.exists()), side)
    try:
        top = git_toplevel(existing)
    except GitUnavailable:
        raise ConfigError(f"{what} : git indisponible — impossible de verifier que {side} "
                          "est hors dossier de travail")
    if top is not None:
        raise ConfigError(f"{what} : {side} est dans un dossier de travail git ({top}) — "
                          "un `git add -A` y embarquerait les valeurs")
    return side


def target_bases(targets):
    """Nom de dossier lateral par cible ; deux cibles homonymes se distinguent par
    huit hex de leur chemin."""
    bases, used = {}, set()
    for target in targets:
        base = target.name or "root"
        if base.lower() in used:
            base = f"{target.name}-{sha256_hex(os.fsencode(str(target)))[:8]}"
        used.add(base.lower())
        bases[normkey(target)] = base
    return bases


def root_of(path, targets):
    key = normkey(path)
    for target in targets:
        root = normkey(target).rstrip(os.sep)
        if key == root or key.startswith(root + os.sep):
            return target
    return Path(path)


def mirror_path(side, path, targets, bases):
    root = root_of(path, targets)
    rel = Path(path).relative_to(root) if root.is_dir() else Path(path.name)
    return side / bases[normkey(root)] / rel


def backup_phase(entries, plans, backup_dir, targets):
    """Toute sauvegarde AVANT la premiere ecriture, chacune verifiee par sha256 :
    un fichier dont la sauvegarde ne se verifie pas est refuse, rien n'est ecrit."""
    bases = target_bases(targets)
    for entry in entries:
        if entry["status"] != "would-redact":
            continue
        plan = plans[id(entry)]
        backup = mirror_path(backup_dir, Path(entry["path"]), targets, bases)
        try:
            backup.parent.mkdir(parents=True, exist_ok=True)
            if plan.get("stream"):
                _copy_file(Path(entry["path"]), backup)
                if _sha256_file(backup) != plan["sha_full"]:
                    raise Refused("sauvegarde non verifiee (sha256 different) — rien ecrit")
            else:
                write_bytes_atomically(backup, plan["raw"], prefix=".backup-tmp-")
                if sha256_hex(backup.read_bytes()) != plan["sha_full"]:
                    raise Refused("sauvegarde non verifiee (sha256 different) — rien ecrit")
        except Refused as exc:
            entry["status"], entry["reason"] = "refused", exc.reason
        except OSError as exc:
            entry["status"], entry["reason"] = "error", type(exc).__name__
        else:
            entry["backup"] = backup.relative_to(backup_dir).as_posix()


def rehearse_tree(entries, plans, side, targets):
    """La repetition : copie de chaque `would-redact`, masque applique SUR LA
    COPIE, relecture. La cible n'est jamais ecrite ; une copie qui ne se relit
    pas a zero marque la cible `refused` — l'operateur ne l'applique pas."""
    bases = target_bases(targets)
    for entry in entries:
        if entry["status"] != "would-redact":
            continue
        plan = plans[id(entry)]
        copy = mirror_path(side, Path(entry["path"]), targets, bases)
        try:
            copy.parent.mkdir(parents=True, exist_ok=True)
            if plan.get("stream"):
                # le chemin par flux : la copie est faite bloc par bloc, le
                # masque y est applique par blocs, la copie est relue par blocs.
                _copy_file(Path(entry["path"]), copy)
                if _sha256_file(copy) != plan["sha_full"]:
                    raise Refused("copie de repetition non verifiee (sha256 different) — rien ecrit")
                tmp = copy.parent / (copy.name + ".redact-tmp-")
                try:
                    _write_stream(copy, plan, tmp)
                    os.replace(str(tmp), str(copy))
                finally:
                    if tmp.exists():
                        try:
                            os.unlink(str(tmp))
                        except OSError:
                            pass
                counts, digest, size, chars = _verify_stream(copy, plan)
                remaining, reread_ok, after_sha = sum(counts), True, digest
            else:
                write_bytes_atomically(copy, plan["raw"], prefix=".copy-tmp-")
                if sha256_hex(copy.read_bytes()) != plan["sha_full"]:
                    raise Refused("copie de repetition non verifiee (sha256 different) — rien ecrit")
                write_bytes_atomically(copy, plan["encode"](plan["new_text"]), prefix=".redact-tmp-")
                after = copy.read_bytes()
        except Refused as exc:
            entry["status"], entry["reason"] = "refused", exc.reason
            continue
        except OSError as exc:
            entry["status"], entry["reason"] = "error", type(exc).__name__
            continue
        if not plan.get("stream"):
            try:
                after_text, _, _ = decode_text(after, _is_jsonl(copy))
            except Refused:
                remaining, reread_ok = entry["occurrences_total"], False
            else:
                remaining, reread_ok = sum(after_text.count(value) for _, value in plan["ordered"]), True
            after_sha = sha256_hex(after)
        entry["rehearsal"] = {
            "copy": copy.relative_to(side).as_posix(),
            "occurrences_after": remaining,
            "reread_ok": reread_ok,
            "copy_sha256_after": after_sha,
            "verified": remaining == 0 and reread_ok,
        }
        if not entry["rehearsal"]["verified"]:
            entry["status"] = "refused"
            entry["reason"] = (f"repetition echouee sur la copie — {remaining} occurrence(s) "
                               f"restante(s), relecture {'OK' if reread_ok else 'echouee'}")


def redact_tree(targets, ordered, max_bytes, apply, keyring_paths, backup_dir=None,
                rehearse_dir=None, stream_bytes=0, entries=None):
    """Deux phases : lire et decider tout, puis sauvegarder tout, puis ecrire tout.
    Une sauvegarde entre deux ecritures laisserait les fichiers suivants sans
    point de restauration. Au-dela de `stream_bytes`, un fichier est lu et ecrit
    par blocs : son contenu n'est jamais tenu en memoire. `entries` : liste
    remplie en place — ce qui est etabli l'est reste si une exception interrompt
    l'arbre (#6011)."""
    tracker = Tracker()
    entries = [] if entries is None else entries
    plans = {}
    for path, kind, skip in iter_targets(targets):
        entry, plan = plan_file(path, kind, skip, ordered, tracker, max_bytes, keyring_paths,
                                stream_bytes)
        entries.append(entry)
        if plan is not None:
            plans[id(entry)] = plan
    if rehearse_dir is not None:
        rehearse_tree(entries, plans, rehearse_dir, targets)
    if apply:
        if backup_dir is not None:
            backup_phase(entries, plans, backup_dir, targets)
        for entry in entries:
            plan = plans.get(id(entry))
            if plan is not None and entry["status"] == "would-redact":
                commit_file(entry, plan, backup_dir)
    return entries


# --- Rapport et manifeste ------------------------------------------------------------


def describe(entry):
    detail = ", ".join(f"{name}={count}" for name, count in sorted(entry["occurrences"].items()))
    return f" ({detail})" if detail else ""


def print_report(outlet, mode, secrets, notes, entries, targets, side=None, side_label=None):
    names = sorted({name for name, _ in secrets})
    title = {"dry-run": "DRY-RUN (aucune ecriture)",
             "rehearse": "REPETITION (caviardement sur copie, cibles intactes)",
             "apply": "APPLY (ecriture sur place)"}[mode]
    outlet.out(f"{TOOL} — {title}")
    outlet.out(f"Valeurs a masquer ({len(secrets)}) : {', '.join(names)}")
    for note in notes:
        outlet.out(f"Note : {note}")
    if side is not None:
        outlet.out(f"{side_label} : {side}")
    for entry in entries:
        path = entry["path"]
        if entry["status"] in ("refused", "error"):
            outlet.out(f"[{entry['status'].upper()}] {path} — {entry['reason']}")
        elif entry["status"] == "clean":
            outlet.out(f"[CLEAN] {path} — 0 occurrence — sha256={entry['sha256_before']}")
        elif entry["status"] == "would-redact":
            line = (f"[{'REHEARSED' if mode == 'rehearse' else 'DRY-RUN'}] {path} — "
                    f"{entry['occurrences_total']} occurrence(s){describe(entry)}")
            if entry["rehearsal"]:
                line += (f" — copie : {entry['occurrences_total']} -> "
                         f"{entry['rehearsal']['occurrences_after']} occurrence(s), "
                         f"{'relue OK' if entry['rehearsal']['reread_ok'] else 'ILLISIBLE'} "
                         f"— {entry['rehearsal']['copy']}")
            outlet.out(line + f" — sha256={entry['sha256_before']}")
        elif entry["status"] == "redacted":
            outlet.out(f"[REDACTED] {path} — {entry['occurrences_total']} occurrence(s) "
                       f"remplacee(s){describe(entry)} — sha256 avant="
                       f"{entry['sha256_before']} apres={entry['sha256_after']}"
                       + (f" — sauvegarde : {entry['backup']}" if entry["backup"] else "")
                       + (f" — {entry['reason']}" if entry["reason"] else ""))
        elif entry["status"] == "rolled-back":
            outlet.out(f"[ROLLED-BACK] {path} — reecriture laissee : {entry['remaining']} "
                       f"occurrence(s) restante(s) — retabli depuis {entry['backup']} "
                       f"({'octets identiques' if entry['restored_ok'] else 'RETABLISSEMENT NON VERIFIE'})")
        elif entry["status"] == "written-unverified":
            outlet.out(f"[WRITTEN-UNVERIFIED] {path} — {entry['occurrences_total']} "
                       f"occurrence(s) remplacee(s){describe(entry)} — {entry['reason']} ; "
                       "occurrences restantes : NON MESUREES")
        elif entry["status"] == "interrupted":
            outlet.out(f"[INTERRUPTED] {path} — {entry['occurrences_total']} occurrence(s) "
                       f"trouvee(s){describe(entry)} — {entry['reason']} ; occurrences "
                       "restantes : NON MESUREES")
        else:
            outlet.out(f"[REMAINING] {path} — {entry['occurrences_total']} occurrence(s) "
                       f"remplacee(s), {entry['remaining']} restante(s){describe(entry)} — "
                       f"sha256 avant={entry['sha256_before']} apres={entry['sha256_after']}")
    totals = summarize(entries, len(targets))
    head = (f"Resume : {totals['targets']} cible(s), {totals['files_scanned']} fichier(s) vu(s), "
            f"{totals['dirs_refused']} dossier(s) refuse(s) — ")
    if mode == "apply":
        # ce qui a ete mesure : les fichiers relus. Le reste (fichiers reecrits
        # sans relecture possible) est compte, et dit non mesure.
        measured = totals["occurrences_remaining"] - totals["occurrences_unmeasured"]
        outlet.out(
            head + f"{totals['files_redacted']} caviarde(s), {totals['files_rolled_back']} "
            f"retabli(s), {totals['files_clean']} "
            f"propre(s), {totals['files_refused']} refuse(s), {totals['files_errors']} en "
            f"erreur, {totals['files_remaining']} avec occurrence restante, "
            f"{totals['files_written_unverified']} ecrit(s) non verifie(s) ; "
            f"{totals['occurrences_replaced']} occurrence(s) remplacee(s), "
            f"{measured} restante(s).")
        if side is not None:
            outlet.out(f"Sauvegarde : {side} — elle PORTE les valeurs : la detruire apres "
                       "verification.")
        outlet.out(
            f"Relecture post-ecriture : {totals['files_redacted'] + totals['files_remaining']} "
            f"fichier(s) relu(s), {measured} occurrence(s) restante(s).")
        if totals["files_written_unverified"]:
            outlet.out(
                f"ATTENTION : {totals['files_written_unverified']} fichier(s) ont ete reecrits "
                "sans relecture possible — ils portent le masque, mais la preuve (sha256 "
                f"apres) manque et {totals['occurrences_unmeasured']} occurrence(s) "
                "restante(s) NE SONT PAS MESUREES : les relire avant de les declarer "
                "caviardes.")
    else:
        close = ("Aucune ecriture sur les cibles." if mode == "rehearse" else "Aucune ecriture.")
        verb = "caviarde(s) sur copie" if mode == "rehearse" else "a caviarder"
        outlet.out(
            head + f"{totals['files_would_redact']} {verb} ({totals['occurrences_found']} "
            f"occurrence(s)), {totals['files_clean']} propre(s), {totals['files_refused']} "
            f"refuse(s), {totals['files_errors']} en erreur. {close}")


def summarize(entries, target_count):
    """Totaux du manifeste. Chaque fichier porte exactement un statut : leur
    somme egale `files_scanned` (en -Apply, `would-redact` vaut 0 ; en dry-run et
    en repetition, `redacted`, `remaining` et `rolled-back` valent 0 ;
    `interrupted` ne vient que d'un geste interrompu par une exception)."""
    files = [e for e in entries if e["kind"] == "file"]

    def count(status):
        return sum(1 for e in files if e["status"] == status)

    return {
        "targets": target_count,
        "files_scanned": len(files),
        "files_redacted": count("redacted"),
        "files_would_redact": count("would-redact"),
        "files_clean": count("clean"),
        "files_refused": count("refused"),
        "files_errors": count("error"),
        "files_remaining": count("remaining"),
        "files_rolled_back": count("rolled-back"),
        "files_written_unverified": count("written-unverified"),
        "files_interrupted": count("interrupted"),
        "dirs_refused": sum(1 for e in entries if e["kind"] == "dir"),
        "occurrences_replaced": sum(e["occurrences_total"] for e in files
                                    if e["status"] in ("redacted", "remaining",
                                                       "written-unverified")),
        "occurrences_found": sum(e["occurrences_total"] for e in files
                                 if e["status"] == "would-redact"),
        "occurrences_remaining": sum(e["remaining"] for e in files
                                     if e["status"] in ("remaining", "rolled-back",
                                                        "written-unverified",
                                                        "interrupted")),
        # la part de `occurrences_remaining` qui n'A PAS ETE MESUREE : celle des
        # fichiers reecrits sans relecture possible, et celle des fichiers dont
        # le geste a ete interrompu. Elle est comptee ci-dessus (rien n'est
        # declare disparu) et nommee ici (rien n'est declare reste).
        "occurrences_unmeasured": sum(e["remaining"] for e in files
                                      if e["status"] in ("written-unverified",
                                                         "interrupted")),
    }


def exit_code(entries):
    # `written-unverified` passe devant : l'ecriture a eu lieu, la preuve
    # n'a pas pu etre faite — c'est plus qu'un echec, et l'appelant doit le
    # dire (EXIT_UNVERIFIED).
    if any(e["status"] == "written-unverified" for e in entries):
        return EXIT_UNVERIFIED
    if any(e["status"] in ("remaining", "rolled-back") for e in entries):
        return EXIT_REMAINING
    if any(e["status"] == "error" for e in entries):
        return EXIT_IO
    if any(e["status"] == "refused" for e in entries):
        return EXIT_REFUSED
    return EXIT_OK


def build_manifest(args, mode, secrets, notes, sources, targets, entries, code, side=None,
                   interrupted=None):
    manifest = {
        "tool": TOOL,
        "schema": SCHEMA,
        "mode": mode,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mask_format": MASK_FORMAT,
        "secret_names": sorted({name for name, _ in secrets}),
        "secret_count": len(secrets),
        "sources": sources,
        "targets": [str(t) for t in targets],
        "notes": notes,
        "totals": summarize(entries, len(targets)),
        "exit_code": code,
        "files": entries,
    }
    if side is not None:
        manifest["rehearse_dir" if mode == "rehearse" else "backup_dir"] = str(side)
    if interrupted is not None:
        # Le geste n'a pas ete jusqu'au bout : tout fichier des cibles qui n'a pas
        # d'entree ici n'a PAS ETE EXAMINE, et `written: null` dit « non etabli ».
        manifest["interrupted"] = interrupted
    return manifest


def manifest_target(args, keyring_paths):
    """Chemin du manifeste, arrete AVANT le geste : un manifeste mal cible ne doit
    pas ecraser un fichier de cles vivant, le trousseau, l'interieur d'un `.git`
    ni un depot nu — les memes gardes qu'une cible (rx#5183, should-fix web2)."""
    if args.manifest:
        path = Path(os.path.abspath(os.path.expanduser(args.manifest)))
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        prefix = "redact-rehearsal-" if getattr(args, "rehearse", None) else "redact-manifest-"
        path = Path.cwd() / f"{prefix}{stamp}.json"
    if path.is_dir():
        raise ConfigError(f"chemin du manifeste : {path} est un dossier")
    # Le manifeste est une seconde voie d'ecriture : un depot ne se reecrit pas
    # plus par elle que par une cible. Predicats de chemin, sans git : le refus
    # tient aussi pour un chemin pas encore existant.
    if inside_git_dir(path):
        raise ConfigError(f"chemin du manifeste : {path} est a l'interieur de .git — "
                          "reecrire un depot est interdit")
    if inside_bare_repo(path):
        raise ConfigError(f"chemin du manifeste : {path} est dans un depot git nu ou "
                          "l'interieur d'un depot sans arbre de travail — reecrire un "
                          "depot est interdit")
    if path.exists() and (is_live_key_file(path)
                          or any(os.path.samefile(path, kp) for kp in keyring_paths)):
        raise ConfigError(f"chemin du manifeste : {path} est un fichier de cles ou le "
                          "trousseau — il ne sera pas ecrase")
    return path


def write_manifest(path, outlet, manifest):
    text = outlet.scrub(json.dumps(manifest, ensure_ascii=False, indent=2)) + "\n"
    write_bytes_atomically(path, text.encode("utf-8"), prefix=".manifest-tmp-")
    return path


def run(args, outlet):
    if args.rehearse and args.apply:
        raise ConfigError("--rehearse et -Apply s'excluent : la repetition d'abord, -Apply ensuite")
    if args.backup_dir and not args.apply:
        raise ConfigError("--backup-dir n'est lu que par -Apply")
    mode = "apply" if args.apply else ("rehearse" if args.rehearse else "dry-run")
    secrets, notes, sources = load_secrets(args)
    ordered = with_escaped_forms(ordered_secrets(secrets))
    check_masks(ordered)
    outlet.ordered = ordered
    targets, missing = resolve_targets(args.paths)
    if missing:
        raise ConfigError("cible inexistante : " + ", ".join(missing))
    keyring_paths = [Path(p).resolve() for p in args.secrets_file or []]
    side, side_label = None, None
    if mode == "rehearse":
        side, side_label = check_side_dir(args.rehearse, targets, "dossier de repetition"), \
            "Dossier de repetition"
    elif mode == "apply" and args.backup_dir:
        side, side_label = check_side_dir(args.backup_dir, targets, "dossier de sauvegarde"), \
            "Dossier de sauvegarde"
    manifest_path = (manifest_target(args, keyring_paths)
                     if args.apply or args.manifest or args.rehearse else None)
    max_bytes = int(args.max_size_mb * 1024 * 1024)
    stream_bytes = int(getattr(args, "stream_above_mb", STREAM_DEFAULT_MB) * 1024 * 1024)
    entries = []
    try:
        redact_tree(targets, ordered, max_bytes, args.apply, keyring_paths,
                    backup_dir=side if mode == "apply" else None,
                    rehearse_dir=side if mode == "rehearse" else None,
                    stream_bytes=stream_bytes, entries=entries)
    except Exception as exc:
        # Un echec inattendu ne doit pas faire perdre la preuve : le manifeste
        # est ecrit malgre tout, avec ce qui est etabli (#6011). Un fichier dont
        # le geste n'a pas termine porte `interrupted` — en -Apply, ecrit ou non :
        # le manifeste ne le dit pas (`written: null`), il ne dit pas « rien
        # ecrit ».
        outlet.err(f"[ERROR] caviardage interrompu ({type(exc).__name__}) — l'etat du disque "
                   "n'est pas etabli pour toutes les cibles ; le manifeste dit ce qui l'est")
        for entry in entries:
            if entry["status"] == "would-redact":
                entry["status"] = "interrupted"
                entry["reason"] = f"geste interrompu ({type(exc).__name__})"
                if mode == "apply":
                    entry["written"] = None
                    entry["remaining"] = entry["occurrences_total"]
                    entry["reason"] += " — ecrit ou non : non etabli"
        code = EXIT_INSTRUMENT
        if manifest_path is not None:
            manifest = build_manifest(args, mode, secrets, notes, sources, targets, entries, code,
                                      side, interrupted=type(exc).__name__)
            try:
                path = write_manifest(manifest_path, outlet, manifest)
            except OSError:
                pass
            else:
                outlet.out(f"Manifeste : {path}")
        return code
    print_report(outlet, mode, secrets, notes, entries, targets, side, side_label)
    code = exit_code(entries)
    if manifest_path is not None:
        manifest = build_manifest(args, mode, secrets, notes, sources, targets, entries, code, side)
        try:
            path = write_manifest(manifest_path, outlet, manifest)
        except OSError as exc:
            outlet.err(f"[ERROR] manifeste non ecrit ({type(exc).__name__}) — le geste est "
                       "fait mais sa preuve manque : ne pas le declarer")
            return EXIT_INSTRUMENT
        outlet.out(f"Manifeste : {path}")
    return code


def build_parser():
    parser = argparse.ArgumentParser(
        prog=TOOL,
        description="Caviarde en place les valeurs d'un trousseau dans des fichiers ou "
                    "dossiers. Dry-run par defaut. La valeur ne se tape jamais : elle vient "
                    "de --secrets-file ou de --from-env.")
    parser.add_argument("paths", nargs="+", metavar="TARGET",
                        help="fichier ou dossier a caviarder (dossier : recursif)")
    parser.add_argument("-Apply", "--apply", dest="apply", action="store_true",
                        help="ecrire les masques sur place et produire un manifeste "
                             "(defaut : dry-run, aucune ecriture)")
    parser.add_argument("--secrets-file", action="append", metavar="FILE",
                        help="trousseau NOM=VALEUR (repetable) ; sans --names, seules les "
                             "entrees au nom evocateur (KEY, TOKEN, SECRET...) sont retenues")
    parser.add_argument("--names", metavar="N1,N2",
                        help="noms a retenir dans le trousseau (exige --secrets-file) ; "
                             "un nom absent : exit 1")
    parser.add_argument("--from-env", metavar="N1,N2",
                        help="variables d'environnement dont la valeur est a masquer — "
                             "le nom seul passe sur la ligne de commande")
    parser.add_argument("--manifest", metavar="FILE",
                        help="chemin du manifeste JSON (en -Apply, defaut : "
                             "./redact-manifest-<UTC>.json ; en dry-run : aucun sauf "
                             "s'il est donne ici)")
    parser.add_argument("--rehearse", metavar="DIR",
                        help="copier chaque fichier a caviarder dans DIR (vide ou absent, hors "
                             "des cibles et de tout depot), y APPLIQUER le masque, relire la "
                             "copie ; cibles intactes, manifeste mode rehearse")
    parser.add_argument("--backup-dir", metavar="DIR",
                        help="-Apply : sauvegarde verifiee (sha256) de chaque fichier AVANT la "
                             "premiere ecriture, dans DIR (vide ou absent, hors des cibles et "
                             "de tout depot) ; une relecture qui laisse une occurrence retablit "
                             "le fichier (`rolled-back`). DIR PORTE les valeurs : le detruire "
                             "apres verification")
    parser.add_argument("--max-size-mb", type=float, default=DEFAULT_MAX_MB, metavar="N",
                        help="taille au-dela de laquelle un fichier est refuse (defaut : "
                             f"{DEFAULT_MAX_MB})")
    parser.add_argument("--stream-above-mb", type=float, default=STREAM_DEFAULT_MB, metavar="N",
                        help="taille au-dela de laquelle un fichier est lu, ecrit et relu par "
                             "blocs — son contenu n'est jamais tenu en memoire (defaut : "
                             f"{STREAM_DEFAULT_MB})")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    soften_console()
    outlet = Outlet()
    try:
        return run(args, outlet)
    except ConfigError as exc:
        outlet.err(f"[ERROR] {exc}")
        return EXIT_CONFIG
    except Exception as exc:  # l'organe ne plante jamais brut : la trace passe au filet
        outlet.err(f"[ERROR] instrument — {type(exc).__name__} :")
        for line in traceback.format_exc().splitlines():
            outlet.err(line)
        return EXIT_INSTRUMENT


if __name__ == "__main__":
    sys.exit(main())
