#!/usr/bin/env bash
# gh-as.sh - run ONE gh command under a GIVEN account, without switching the seat (#5533).
#
# Every session of a seat shares one active gh account (hosts.yml), and `gh auth switch`
# rewrites it for all of them: a lane that switches makes its neighbours fail or act
# under the wrong account (ai-01, 19/12: private repos answered 404 for seven minutes
# after a neighbouring session switched the seat). This wrapper replaces the switch:
# it reads the STORED token of the asked account (`gh auth token --user X` leaves the
# active account alone), asserts the identity that token resolves to, then runs gh with
# that token in ITS environment only.
#
#   bash scripts/github/gh-as.sh <account> <gh args...>
#   bash scripts/github/gh-as.sh myia-ai-01 pr review 5606 --repo jsboige/roo-extensions \
#       --approve --body-file "$TEMP/review.md"
#
# Contract:
#   - the token lives in one shell variable and in the environment of the one gh process:
#     never printed, never logged, never on a command line (tracing is turned off);
#   - `gh auth ...` is refused here (exit 64), also after leading global options
#     (`--hostname x`, `--hostname=x`, `-R x`, `--repo x`, `--`): the wrapper replaces
#     the switch, it never serves a token;
#   - an account name outside the GitHub login alphabet is refused (exit 64) before
#     any call and before it reaches a message;
#   - no stored credential for the account: exit 2, nothing run;
#   - the identity cannot be asserted, or is not the asked account: exit 3, nothing run;
#   - gh not found: exit 127.
#   Anything else is gh's own exit code. Stdout is gh's stdout; the single trace line
#   goes to stderr. The seat's active account and the caller's environment are untouched;
#   the one gh process runs with GH_TOKEN only (GITHUB_TOKEN is removed).
#
# Limits: the identity is asserted against github.com and GH_HOST is not neutralised
# (the final command inherits it); `gh auth token --user` is case-sensitive (the exact
# stored spelling is required, e.g. ALICE does not find alice).
#
# Needs gh >= 2.40 (multi-account: `gh auth token --user`). PowerShell sessions use the
# sibling gh-as.ps1, same contract.

# Off first: a caller traced with `bash -x` would otherwise echo the line that puts the
# token in the environment, value included.
set +x

usage() {
    echo "usage: bash scripts/github/gh-as.sh <account> <gh args...>   (gh >= 2.40)" >&2
}

refuse() {
    echo "[gh-as] REFUSED ($1): $2" >&2
    exit "$1"
}

[ $# -ge 2 ] || { usage; refuse 64 "an account and a gh command are both required; nothing was run"; }

account="$1"
shift

# GitHub logins: letters, digits, hyphens, optional [bot] suffix. Anything else (empty,
# option, space, newline, command substitution) is refused before the name reaches gh
# or a message.
[[ "$account" =~ ^[A-Za-z0-9][A-Za-z0-9-]*(\[bot\])?$ ]] \
    || refuse 64 "the account name is not a GitHub login; nothing was run"

# Skip the global options gh accepts before the command word, so `auth` cannot hide
# behind one (`--hostname x`, `--hostname=x`, `-R x`, `--repo x`, `--`).
probe=("$@")
index=0
while [ "$index" -lt "${#probe[@]}" ]; do
    arg="${probe[$index]}"
    case "$arg" in
        --) index=$((index + 1)) ;;
        --hostname|--repo|-R) index=$((index + 2)) ;;
        --hostname=*|--repo=*|-R=*) index=$((index + 1)) ;;
        -*) index=$((index + 1)) ;;
        *) break ;;
    esac
done
verb="${probe[$index]:-}"
case "${verb,,}" in
    auth)
        refuse 64 "\`gh auth ...\` does not go through gh-as: it replaces the switch and never serves a token; nothing was run"
        ;;
esac

command -v gh >/dev/null 2>&1 || refuse 127 "gh not found on PATH; nothing was run"

# The read goes to the STORED credentials, whatever the caller's environment holds.
token="$(env -u GH_TOKEN -u GITHUB_TOKEN gh auth token --user "$account" 2>/dev/null)" \
    || refuse 2 "no stored credential for account '$account' (gh auth token exit $?); nothing was run"

[ -n "$token" ] || refuse 2 "no stored credential for account '$account' (gh auth token read nothing); nothing was run"

login="$(GH_TOKEN="$token" env -u GITHUB_TOKEN gh api user --jq .login 2>/dev/null)" \
    || refuse 3 "the identity of account '$account' could not be asserted (gh api user exit $?); nothing was run"

# GitHub logins are case-insensitive.
[ "${login,,}" = "${account,,}" ] \
    || refuse 3 "the stored token of '$account' resolves to '$login'; nothing was run"

echo "[gh-as] gh $verb as $account (identity asserted by GET /user; the seat's active account is untouched)" >&2

GH_TOKEN="$token" exec env -u GITHUB_TOKEN gh "$@"
