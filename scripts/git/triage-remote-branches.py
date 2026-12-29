#!/usr/bin/env python3
"""
triage-remote-branches.py - Classe les branches distantes d'un depot GitHub par leur PR (#5947).

Usage :
    python scripts/git/triage-remote-branches.py --repo OWNER/NAME
    python scripts/git/triage-remote-branches.py --repo OWNER/NAME --manifest FILE
    python scripts/git/triage-remote-branches.py --repo OWNER/NAME --keep 'release/*' --keep main
    python scripts/git/triage-remote-branches.py --repo OWNER/NAME --apply --bundle-dir DIR

LECTURE SEULE PAR DEFAUT : sans --apply, aucun appel d'ecriture n'est emis et
rien n'est ecrit hors du manifeste demande. --apply ne supprime QUE la classe
DELIVERED, et seulement apres cinq gardes :

  1. la liste `illisible` est VIDE ; sinon RIEN n'est supprime ;
  2. UN bundle par EXECUTION (son nom porte l'heure UTC) : un second passage
     n'ecrase jamais la sauvegarde du premier, et un chemin deja pris est
     refuse ;
  3. UN SEUL bundle porte tout le lot (les objets sont partages), verifie par
     `git bundle verify` ; les refs passent par l'entree standard
     (`--stdin`) : une ligne de commande de 35 000 caracteres ne passe pas
     sous Windows (limite 32 767) ;
  4. le SHA que le bundle contient pour la branche (`git bundle list-heads`)
     est compare au tip qui a ete lu : un bundle valide d'un AUTRE depot est
     refuse ;
  5. le tip distant est relu, et doit etre identique a celui qui a ete lu.

Classes (#5400), premier motif gagne :
    PROTECTED  la branche par defaut, ou un nom couvert par --keep
    OPEN       une PR ouverte sur cette branche
    MIRROR     le depot est un fork et la meme branche existe amont au meme tip
    DELIVERED  une PR fusionnee dont la TETE est exactement ce tip
    MOVED      une PR fusionnee, mais le tip a bouge depuis : jamais supprime
    CLOSED     une PR fermee sans fusion (lecture seule)
    NO-PR      aucune PR (lecture seule)

Ce qui n'a pas pu etre lu est NOMME, et le code de sortie n'est alors pas un
succes (exit 2) : un instrument muet ne vaut pas un depot vide. Une
suppression refusee est nommee aussi (exit 3).

Lecture : GraphQL, pages de 100 branches ; `associatedPullRequests` donne l'etat
et la tete en un appel. 5 000 branches coutent une quarantaine de requetes.
"""
import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from urllib.parse import quote

ISSUE = "#5947"
CAMPAIGN = "#5400"

CLASS_PROTECTED = "PROTECTED"
CLASS_OPEN = "OPEN"
CLASS_MIRROR = "MIRROR"
CLASS_DELIVERED = "DELIVERED"
CLASS_MOVED = "MOVED"
CLASS_CLOSED = "CLOSED"
CLASS_NO_PR = "NO-PR"

ALL_CLASSES = [
    CLASS_PROTECTED, CLASS_OPEN, CLASS_MIRROR, CLASS_DELIVERED,
    CLASS_MOVED, CLASS_CLOSED, CLASS_NO_PR,
]

EXIT_OK = 0
EXIT_USAGE = 1
EXIT_UNREADABLE = 2
EXIT_APPLY_INCOMPLETE = 3

PAGE_SIZE = 100
PR_PAGE = 10
PR_PAGE_DEEP = 50

BRANCH_QUERY = """
query($owner:String!,$name:String!,$after:String){
  repository(owner:$owner,name:$name){
    defaultBranchRef{name}
    isFork
    parent{nameWithOwner}
    refs(refPrefix:"refs/heads/",first:%d,after:$after){
      nodes{
        name
        target{... on Commit{oid}}
        associatedPullRequests(first:%d){totalCount nodes{number state merged headRefOid headRefName repository{nameWithOwner}}}
      }
      pageInfo{hasNextPage endCursor}
    }
  }
}
""" % (PAGE_SIZE, PR_PAGE)

UPSTREAM_QUERY = """
query($owner:String!,$name:String!,$after:String){
  repository(owner:$owner,name:$name){
    refs(refPrefix:"refs/heads/",first:%d,after:$after){
      nodes{name target{... on Commit{oid}}}
      pageInfo{hasNextPage endCursor}
    }
  }
}
""" % PAGE_SIZE

DEEP_PR_QUERY = """
query($owner:String!,$name:String!,$branch:String!){
  repository(owner:$owner,name:$name){
    ref(qualifiedName:$branch){
      associatedPullRequests(first:%d){totalCount nodes{number state merged headRefOid headRefName repository{nameWithOwner}}}
    }
  }
}
""" % PR_PAGE_DEEP

CURSOR_RE = re.compile(r"^[A-Za-z0-9+/=_-]{1,512}$")


class GhError(RuntimeError):
    """Panne d'instrument : sortie non-JSON, code != 0, timeout."""


class PullRequest:
    """PR associee a une branche : etat, tete, numero, depot qui la porte.

    `repository` est le depot QUI PORTE la PR : sur un fork, une PR peut
    venir du depot amont (`MadAppGang/claudish#355`, et non
    `jsboige/claudish#355`). C'est ce nom qui doit figurer dans la preuve.
    """

    def __init__(self, number, state, merged, head_ref_oid, head_ref_name,
                 repository=""):
        self.number = number
        self.state = state
        self.merged = bool(merged)
        self.head_ref_oid = head_ref_oid or ""
        self.head_ref_name = head_ref_name or ""
        self.repository = repository or ""


class Branch:
    """Branche distante : nom, tip, PRs associees."""

    def __init__(self, name, tip, prs=None):
        self.name = name
        self.tip = tip
        self.prs = prs or []


class RepoMeta:
    """Ce que le depot dit de lui-meme : branche par defaut, fork, parent."""

    def __init__(self, default_branch="", is_fork=False, parent=""):
        self.default_branch = default_branch
        self.is_fork = is_fork
        self.parent = parent


class Row:
    """Une ligne du manifeste : nom, tip, PR, classe, preuve."""

    def __init__(self, name, tip, pull_request, klass, proof):
        self.name = name
        self.tip = tip
        self.pull_request = pull_request
        self.klass = klass
        self.proof = proof

    def as_line(self):
        return "\t".join([
            self.name,
            self.tip,
            "" if self.pull_request is None else str(self.pull_request),
            self.klass,
            self.proof,
        ])


def run_gh(args, timeout=120):
    """`gh api ...` -> JSON parse. Toute panne devient GhError."""
    cmd = ["gh", "api"] + list(args)
    try:
        result = subprocess.run(
            cmd, capture_output=True, check=False, timeout=timeout,
            encoding="utf-8", errors="replace",
        )
    except subprocess.TimeoutExpired as e:
        raise GhError("timeout apres %ss sur %s" % (timeout, " ".join(cmd))) from e
    if result.returncode != 0:
        stderr = (result.stderr or "").strip().splitlines()
        tail = stderr[-1] if stderr else ""
        raise GhError("exit %d: %s" % (result.returncode, tail))
    try:
        return json.loads(result.stdout or "{}")
    except json.JSONDecodeError as e:
        raise GhError("reponse non-JSON: %s" % e) from e


def _pr_from_node(node):
    repository = (node.get("repository") or {}).get("nameWithOwner") or ""
    return PullRequest(
        node.get("number"),
        node.get("state") or "",
        node.get("merged"),
        node.get("headRefOid"),
        node.get("headRefName"),
        repository,
    )


def _graphql(query, variables):
    """Une requete GraphQL. `variables` : dict de valeurs String."""
    args = ["graphql", "-f", "query=" + query]
    for key, value in variables.items():
        if value is None:
            continue
        args += ["-f", "%s=%s" % (key, value)]
    payload = run_gh(args)
    if payload.get("errors"):
        first = payload["errors"][0]
        raise GhError("GraphQL: %s" % (first.get("message") or first))
    data = payload.get("data")
    if not isinstance(data, dict):
        raise GhError("GraphQL: reponse sans donnees")
    return data


def _split_repo(repo):
    if "/" not in repo:
        raise GhError("repo illisible: %s (attendu OWNER/NAME)" % repo)
    owner, name = repo.split("/", 1)
    if not owner or not name:
        raise GhError("repo illisible: %s (attendu OWNER/NAME)" % repo)
    return owner, name


def read_branches(repo):
    """Lit toutes les branches (pages de 100) et les PRs associees.

    Retourne (RepoMeta, [Branch], [noms illisibles]).
    """
    owner, name = _split_repo(repo)
    meta = RepoMeta()
    branches = []
    unreadable = []
    cursor = None
    first = True
    while True:
        variables = {"owner": owner, "name": name, "after": cursor}
        try:
            data = _graphql(BRANCH_QUERY, variables)
        except GhError as e:
            unreadable.append("page %s: %s" % ("1" if first else "cursor=%s" % cursor, e))
            break
        repository = (data.get("repository") or {})
        if first:
            default_ref = repository.get("defaultBranchRef") or {}
            meta.default_branch = default_ref.get("name") or ""
            meta.is_fork = bool(repository.get("isFork"))
            parent = repository.get("parent") or {}
            meta.parent = parent.get("nameWithOwner") or ""
        refs = repository.get("refs") or {}
        for node in refs.get("nodes") or []:
            target = node.get("target") or {}
            tip = target.get("oid") or ""
            associated = node.get("associatedPullRequests") or {}
            prs = [_pr_from_node(n) for n in associated.get("nodes") or []]
            branch = Branch(node.get("name") or "", tip, prs)
            if (associated.get("totalCount") or 0) > PR_PAGE:
                _deep_prs(repo, branch, unreadable)
            branches.append(branch)
        page_info = refs.get("pageInfo") or {}
        if not page_info.get("hasNextPage"):
            break
        cursor = page_info.get("endCursor") or ""
        first = False
        if not cursor or not CURSOR_RE.match(cursor):
            unreadable.append("curseur de page illisible: %r" % cursor)
            break
    return meta, branches, unreadable


def _deep_prs(repo, branch, unreadable):
    """Relit les PRs d'une branche qui en a plus que la page : si le compte
    reste au-dela de la page profonde, la branche est nommee illisible."""
    owner, name = _split_repo(repo)
    try:
        data = _graphql(DEEP_PR_QUERY, {
            "owner": owner, "name": name,
            "branch": "refs/heads/" + branch.name,
        })
    except GhError as e:
        unreadable.append("PRs de %s: %s" % (branch.name, e))
        return
    repository = data.get("repository") or {}
    ref = repository.get("ref") or {}
    associated = ref.get("associatedPullRequests") or {}
    if (associated.get("totalCount") or 0) > PR_PAGE_DEEP:
        unreadable.append("PRs de %s: plus de %d PRs associees" % (branch.name, PR_PAGE_DEEP))
        return
    branch.prs = [_pr_from_node(n) for n in associated.get("nodes") or []]


def read_upstream(parent):
    """Tips des branches du depot amont (pour la classe MIRROR)."""
    owner, name = _split_repo(parent)
    tips = {}
    cursor = None
    first = True
    while True:
        try:
            data = _graphql(UPSTREAM_QUERY, {"owner": owner, "name": name, "after": cursor})
        except GhError as e:
            raise GhError("amont %s: %s" % (parent, e)) from e
        repository = data.get("repository") or {}
        refs = repository.get("refs") or {}
        for node in refs.get("nodes") or []:
            target = node.get("target") or {}
            tips[node.get("name") or ""] = target.get("oid") or ""
        page_info = refs.get("pageInfo") or {}
        if not page_info.get("hasNextPage"):
            break
        cursor = page_info.get("endCursor") or ""
        first = False
        if not cursor or not CURSOR_RE.match(cursor):
            raise GhError("amont %s: curseur de page illisible" % parent)
    return tips


def classify_branch(branch, meta, keep_patterns=None, upstream_tips=None, repo=""):
    """Classe une branche. Retourne (classe, preuve, numero de PR ou None).

    Premier motif gagne : PROTECTED, OPEN, MIRROR, DELIVERED, MOVED, CLOSED,
    NO-PR. Une PR fusionnee dont la tete n'est plus le tip du moment est
    MOVED : elle n'est jamais supprimee.

    `repo` nomme le depot dans la preuve : sur un fork, `pr#355` est
    ambigu (la PR peut venir du depot amont). Le depot porte par la PR
    prime : c'est lui qui figure dans la preuve.
    """
    keep_patterns = keep_patterns or []
    upstream_tips = upstream_tips or {}

    def proof_pr(text, pr=None):
        owner = (getattr(pr, "repository", "") or "") or repo
        return "%s (%s)" % (text, owner) if owner else text

    if branch.name == meta.default_branch:
        return CLASS_PROTECTED, "default branch", None
    for pattern in keep_patterns:
        if fnmatch.fnmatch(branch.name, pattern):
            return CLASS_PROTECTED, "keep:%s" % pattern, None

    for pr in branch.prs:
        if pr.state == "OPEN":
            return CLASS_OPEN, proof_pr("pr#%s OPEN" % pr.number, pr), pr.number

    if meta.is_fork and upstream_tips.get(branch.name) == branch.tip and branch.tip:
        return CLASS_MIRROR, "mirror of %s@%s" % (meta.parent, branch.name), None

    merged = [pr for pr in branch.prs if pr.state == "MERGED" or pr.merged]
    for pr in merged:
        if pr.head_ref_oid and pr.head_ref_oid == branch.tip:
            return CLASS_DELIVERED, proof_pr(
                "pr#%s merged head=%s" % (pr.number, pr.head_ref_oid), pr), pr.number
    if merged:
        pr = merged[0]
        return CLASS_MOVED, proof_pr(
            "pr#%s merged head=%s tip=%s" % (pr.number, pr.head_ref_oid or "?", branch.tip), pr), pr.number

    for pr in branch.prs:
        if pr.state == "CLOSED" and not pr.merged:
            return CLASS_CLOSED, proof_pr("pr#%s closed without merge" % pr.number, pr), pr.number

    return CLASS_NO_PR, "no pull request", None


def ref_path(branch):
    """Nom de branche encode pour l'URL de l'API.

    `#` et `%` sont legal dans un nom de branche : non encodes, `#2` tronque
    le nom dans l'appel DELETE et `%` est un escape incomplet.
    """
    return quote(branch, safe="/")


def read_ref_tip(repo, branch):
    """Tip distant courant d'une branche (relecture avant suppression)."""
    owner, name = _split_repo(repo)
    payload = run_gh(["repos/%s/%s/git/ref/heads/%s" % (owner, name, ref_path(branch))])
    obj = payload.get("object") or {}
    return obj.get("sha") or ""


def delete_ref(repo, branch):
    """Supprime la branche distante. Retourne (ok, message)."""
    owner, name = _split_repo(repo)
    try:
        run_gh(["-X", "DELETE", "repos/%s/%s/git/refs/heads/%s" % (owner, name, ref_path(branch))])
    except GhError as e:
        return False, str(e)
    return True, "deleted"


def run_git(args, local_repo=".", timeout=300, stdin_bytes=None):
    """git -C <local_repo> ... -> (code, stdout, stderr).

    `stdin_bytes` envoie des OCTETS sur l'entree standard : en mode texte,
    Windows ajoute un `\\r` que git refuse dans une liste de refs. Les refs
    passent donc par `--stdin`, jamais par la ligne de commande (35 000
    caracteres pour claudish, limite Windows : 32 767).

    Une panne d'OS (ligne de commande trop longue, executable absent) est
    transformee en code 125 : un refus nomme, jamais une traceback.
    """
    cmd = ["git"]
    if local_repo:
        cmd += ["-C", local_repo]
    cmd += list(args)
    try:
        if stdin_bytes is None:
            result = subprocess.run(
                cmd, capture_output=True, check=False, timeout=timeout,
                encoding="utf-8", errors="replace",
            )
        else:
            result = subprocess.run(
                cmd, input=stdin_bytes, capture_output=True, check=False,
                timeout=timeout,
            )
    except subprocess.TimeoutExpired:
        return 124, "", "timeout apres %ss" % timeout
    except OSError as e:
        return 125, "", "OSError: %s" % e
    out = result.stdout or ""
    err = result.stderr or ""
    if isinstance(out, bytes):
        out = out.decode("utf-8", "replace")
    if isinstance(err, bytes):
        err = err.decode("utf-8", "replace")
    return result.returncode, out, err


def utc_stamp():
    """Horodatage UTC du passage : l'identite du fichier de bundle."""
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def bundle_path(bundle_dir, repo, stamp):
    """Nom du bundle du lot : UN fichier par EXECUTION.

    Le nom porte le depot et l'heure UTC du passage : une seconde execution
    n'ecrase donc jamais la sauvegarde de la premiere, et deux branches qui
    ne different que par `/` ou `_` ne peuvent pas se retrouver dans le meme
    fichier.
    """
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", repo.replace("/", "_"))
    return os.path.join(bundle_dir, "triage-%s-%s.bundle" % (safe, stamp))


def triage_ref(branch):
    """Ref locale qui porte la branche dans le clone de sauvegarde."""
    return "refs/triage/%s" % branch


def parse_list_heads(text):
    """`git bundle list-heads` -> {ref: sha}."""
    heads = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        sha, _, ref = line.partition(" ")
        ref = ref.strip()
        if ref:
            heads[ref] = sha.strip()
    return heads


def _tail(text, code):
    """Derniere ligne utile d'une sortie d'outil."""
    lines = (text or "").strip().splitlines()
    return lines[-1] if lines else "code %d" % code


def prepare_batch_bundle(rows, repo, bundle_dir, local_repo, remote, stamp=None):
    """Fabrique et VERIFIE UN SEUL bundle pour tout le lot.

    Retourne (ok, chemin, {ref: sha}, motif). Le bundle porte toutes les
    branches du lot : les objets sont partages (858 copies de l'historique
    deviennent un), il n'y a plus de collision de nom de fichier, et
    `list-heads` donne le SHA que le bundle porte pour chaque branche.

    Le fichier porte l'heure UTC du passage : un second passage n'ecrase
    donc jamais la sauvegarde du premier, et un chemin deja pris est refuse.

    Les refspecs du `fetch` et les refs du `bundle create` passent par
    l'entree standard (`--stdin`, en octets) : la ligne de commande ne peut
    pas depasser la limite Windows de 32 767 caracteres.
    """
    path = bundle_path(bundle_dir, repo, stamp or utc_stamp())
    if os.path.exists(path):
        return False, path, {}, "fichier de bundle deja existant: %s" % path
    refspecs = []
    refs = []
    for row in rows:
        ref = triage_ref(row.name)
        refspecs.append("+refs/heads/%s:%s" % (row.name, ref))
        refs.append(ref)
    code, _out, err = run_git(
        ["fetch", "--no-tags", "--stdin", remote], local_repo,
        stdin_bytes=("\n".join(refspecs) + "\n").encode("utf-8"))
    if code != 0:
        return False, path, {}, "fetch refuse: %s" % _tail(err, code)
    code, _out, err = run_git(
        ["bundle", "create", path, "--stdin"], local_repo,
        stdin_bytes=("\n".join(refs) + "\n").encode("utf-8"))
    if code != 0:
        return False, path, {}, "bundle create refuse: %s" % _tail(err, code)
    code, out, err = run_git(["bundle", "verify", path], local_repo)
    if code != 0:
        return False, path, {}, "bundle verify refuse: %s" % _tail(err, code)
    code, out, err = run_git(["bundle", "list-heads", path], local_repo)
    if code != 0:
        return False, path, {}, "bundle list-heads refuse: %s" % _tail(err, code)
    return True, path, parse_list_heads(out), "verified"


def apply_deletions(rows, repo, bundle_dir, local_repo=".", remote="origin",
                    stamp=None):
    """Supprime les branches DELIVERED, sous cinq gardes.

    1. la liste `illisible` est vide : c'est l'appelant qui la verifie, et il
       ne lance rien si elle ne l'est pas ;
    2. le fichier de bundle porte l'heure UTC du passage : un second passage
       n'ecrase jamais la sauvegarde du premier, et un chemin deja pris est
       refuse ;
    3. UN SEUL bundle porte tout le lot, verifie (`git bundle verify`), les
       refs passant par l'entree standard (`--stdin`) ;
    4. le SHA que le bundle porte pour la branche (`git bundle list-heads`)
       est compare au tip qui a ete lu : un bundle valide d'un autre depot
       est refuse ;
    5. le tip distant est relu, et doit etre identique a celui qui a ete lu.

    Chaque refus est nomme.
    """
    targets = [row for row in rows if row.klass == CLASS_DELIVERED]
    results = []
    if not targets:
        return results
    ok, path, heads, reason = prepare_batch_bundle(
        targets, repo, bundle_dir, local_repo, remote, stamp)
    if not ok:
        return [{"branch": row.name, "deleted": False, "reason": reason} for row in targets]
    for row in targets:
        sha = heads.get(triage_ref(row.name))
        if not sha:
            results.append({
                "branch": row.name, "deleted": False,
                "reason": "absent du bundle %s" % path,
            })
            continue
        if sha != row.tip:
            results.append({
                "branch": row.name, "deleted": False,
                "reason": "SHA du bundle different du tip lu (%s != %s)" % (sha, row.tip),
            })
            continue
        try:
            tip = read_ref_tip(repo, row.name)
        except GhError as e:
            results.append({"branch": row.name, "deleted": False, "reason": "tip illisible: %s" % e})
            continue
        if tip != row.tip:
            results.append({
                "branch": row.name, "deleted": False,
                "reason": "tip deplace (%s lu, %s distant)" % (row.tip, tip),
            })
            continue
        ok, message = delete_ref(repo, row.name)
        results.append({
            "branch": row.name, "deleted": ok, "bundle": path, "reason": message,
        })
    return results


def write_manifest(path, rows, unreadable):
    """Ecrit le manifeste : une ligne par branche (et les noms illisibles)."""
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("# name\ttip\tpull_request\tclass\tproof\n")
        for row in rows:
            handle.write(row.as_line() + "\n")
        for name in unreadable:
            handle.write("# illisible\t%s\n" % name)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Classe les branches distantes d'un depot par leur PR (%s)." % ISSUE)
    parser.add_argument("--repo", required=True, help="OWNER/NAME")
    parser.add_argument("--manifest", help="fichier ou ecrire une ligne par branche")
    parser.add_argument("--keep", action="append", default=[], metavar="PATTERN",
                        help="nom de branche protege (motif glob, repetable)")
    parser.add_argument("--apply", action="store_true",
                        help="supprimer la classe DELIVERED (lecture seule par defaut)")
    parser.add_argument("--bundle-dir", help="dossier des bundles (requis avec --apply)")
    parser.add_argument("--local-repo", default=".", help="clone local utilise pour les bundles")
    parser.add_argument("--remote", default="origin", help="remote git du clone local")
    parser.add_argument("--json", action="store_true", help="sortie JSON")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    try:
        _split_repo(args.repo)
    except GhError as e:
        print("[USAGE] %s" % e, file=sys.stderr)
        return EXIT_USAGE
    if args.apply and not args.bundle_dir:
        print("[USAGE] --apply exige --bundle-dir", file=sys.stderr)
        return EXIT_USAGE
    if args.apply and not os.path.isdir(args.bundle_dir):
        print("[USAGE] --bundle-dir absent: %s" % args.bundle_dir, file=sys.stderr)
        return EXIT_USAGE

    try:
        meta, branches, unreadable = read_branches(args.repo)
    except GhError as e:
        print("[ILLISIBLE] %s: %s" % (args.repo, e), file=sys.stderr)
        return EXIT_UNREADABLE

    upstream_tips = {}
    if meta.is_fork and meta.parent:
        try:
            upstream_tips = read_upstream(meta.parent)
        except GhError as e:
            unreadable.append(str(e))

    rows = []
    for branch in branches:
        klass, proof, pull_request = classify_branch(
            branch, meta, args.keep, upstream_tips, args.repo)
        rows.append(Row(branch.name, branch.tip, pull_request, klass, proof))

    counts = {name: 0 for name in ALL_CLASSES}
    for row in rows:
        counts[row.klass] = counts.get(row.klass, 0) + 1

    applied = []
    apply_refused = None
    if args.apply:
        if unreadable:
            # Garde 1 : une liste illisible non vide interdit TOUTE suppression.
            # Une branche dont la lecture profonde a echoue peut cacher une PR
            # ouverte : sa classe n'est pas fiable, elle ne doit pas etre
            # supprimee.
            apply_refused = ("liste illisible non vide (%d entrees) : aucune branche n'est supprimee"
                             % len(unreadable))
            applied = [{"branch": "(lot)", "deleted": False, "reason": apply_refused}]
            print("[SUPPRESSION REFUSEE] %s" % apply_refused, file=sys.stderr)
        else:
            applied = apply_deletions(rows, args.repo, args.bundle_dir, args.local_repo, args.remote)

    if args.manifest:
        write_manifest(args.manifest, rows, unreadable)

    if args.json:
        print(json.dumps({
            "repo": args.repo,
            "default_branch": meta.default_branch,
            "is_fork": meta.is_fork,
            "parent": meta.parent,
            "counts": counts,
            "branches": [
                {"name": r.name, "tip": r.tip, "pull_request": r.pull_request,
                 "class": r.klass, "proof": r.proof} for r in rows
            ],
            "unreadable": unreadable,
            "applyRefused": apply_refused,
            "applied": applied,
        }, ensure_ascii=False, indent=2))
    else:
        print("depot %s : %d branches, branche par defaut %s%s" % (
            args.repo, len(rows), meta.default_branch or "?",
            ", fork de %s" % meta.parent if meta.parent else ""))
        for name in ALL_CLASSES:
            print("  %-10s %d" % (name, counts.get(name, 0)))
        if args.manifest:
            print("manifeste : %s" % args.manifest)
        for entry in applied:
            print("  %-8s %s (%s)" % (
                "SUPPRIME" if entry["deleted"] else "REFUSE", entry["branch"], entry["reason"]))
        for name in unreadable:
            print("  ILLISIBLE %s" % name, file=sys.stderr)

    if apply_refused:
        return EXIT_APPLY_INCOMPLETE
    if unreadable:
        return EXIT_UNREADABLE
    if any(not entry["deleted"] for entry in applied):
        return EXIT_APPLY_INCOMPLETE
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
