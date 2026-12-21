#!/usr/bin/env python3
"""pr_range_base.py - the commit a pull-request gate scans from (#5587).

A gate bounded on origin/main hands a STACKED PR (base wt/**) the commits of its
parent branch as well. Measured on rx#5578 (base wt/5564-search-census, head
0c5fa891b): origin/main..HEAD held 4 commits, 2 of them the PR's own, and the
three-dot diff carried 1853 insertions where 322 were the PR's. Over-inclusion
is the safe direction (more is checked, never less), but it reddens a child PR
on its parent's commits and runs the submodule-pointer check for a pointer the
child never touched.

The base of the range is the tip of the PR's base branch when the event fires:
github.event.pull_request.base.sha. A PR's own commits are <base>..HEAD whatever
that branch is, and whether or not it moved since the fork point (commits the
base gained later are not in HEAD, so they leave the range).

Surfaces - both pass PR_RANGE_BASE: ${{ github.event.pull_request.base.sha }}:
  .github/workflows/lane-signature.yml
      -> check_lane_signature.py "<base>..HEAD"
  .github/workflows/ci.yml (check-submodule-pointer)
      -> git diff --name-only "<base>...HEAD"

Usage :
    PR_RANGE_BASE=<sha> python3 scripts/git/pr_range_base.py [--repo <chemin>] [--fallback <ref>]
    python3 scripts/git/pr_range_base.py --base <sha> [--repo <chemin>] [--fallback <ref>]

Prints the 40-hex commit to scan from. Outside a PR event (no base given) or when
the base given is not a commit of the local clone, prints the fallback (default
origin/main): an unusable base is never read as "nothing to scan".

Exit codes (famille check_lane_signature) :
    0  = a base was printed
    2  = instrument (git unavailable, --repo unreadable, fallback unknown)
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

ENV_BASE = "PR_RANGE_BASE"
DEFAULT_FALLBACK = "origin/main"


def run_git(args, cwd=None):
    proc = subprocess.run(["git", *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", cwd=cwd)
    return proc.returncode, proc.stdout, proc.stderr


def resolve_commit(rev, cwd):
    """Full sha of `rev` when it names one commit of the repo at `cwd`, else None.

    `--end-of-options` : la valeur vient de l'evenement (ou de l'appelant) - un
    rev qui ressemble a une option n'en devient pas une.
    """
    if not rev or "\n" in rev:
        return None
    rc, out, _ = run_git(["rev-parse", "--verify", "--quiet", "--end-of-options",
                          f"{rev}^{{commit}}"], cwd=cwd)
    if rc != 0:
        return None
    sha = out.strip()
    is_hex40 = len(sha) == 40 and all(c in "0123456789abcdef" for c in sha)
    return sha if is_hex40 else None


def main():
    ap = argparse.ArgumentParser(
        description="Base de plage d'une gate de PR : la pointe de la branche de base "
                    f"de la PR, repli {DEFAULT_FALLBACK} hors PR (#5587)")
    ap.add_argument("--base", metavar="SHA", default=None,
                    help=f"pointe de la branche de base de la PR (defaut : variable {ENV_BASE})")
    ap.add_argument("--fallback", metavar="REF", default=DEFAULT_FALLBACK,
                    help=f"repli quand aucune base utilisable (defaut : {DEFAULT_FALLBACK})")
    ap.add_argument("--repo", metavar="PATH", default=None,
                    help="depot ou worktree concerne (defaut : repertoire courant)")
    args = ap.parse_args()

    cwd = args.repo
    if cwd is not None and not Path(cwd).is_dir():
        print(f"[ERROR] --repo : repertoire introuvable : {cwd}", file=sys.stderr)
        sys.exit(2)

    if args.base is not None:
        given, source = args.base, "--base"
    else:
        given, source = os.environ.get(ENV_BASE), ENV_BASE

    sha = resolve_commit(given, cwd)
    if sha is not None:
        print(sha)
        sys.exit(0)

    given = (given or "").strip()
    why = "aucune base donnee" if not given else f"base introuvable dans le depot : {given!r}"
    print(f"[pr_range_base] {source} inutilisable ({why}) - repli sur {args.fallback}",
          file=sys.stderr)
    sha = resolve_commit(args.fallback, cwd)
    if sha is None:
        print(f"[ERROR] repli inconnu : {args.fallback!r}", file=sys.stderr)
        sys.exit(2)
    print(sha)
    sys.exit(0)


if __name__ == "__main__":
    main()
