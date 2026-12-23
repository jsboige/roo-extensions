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
#   - gh not found: exit 127;
#   - a command that WRITES under an account GitHub hides (#5494): exit 65, nothing run.
#     What a hidden account posts is invisible to the other lanes. Before a write
#     (`issue|pr` with create|comment|close|reopen|edit|review|merge, `api` with a
#     payload or a method other than GET) the account is asked about with ONE request
#     without any token, GET /users/<account>: 404 -> refused, 200 -> the command runs,
#     any other answer (no network included) -> the command runs, with ONE warning
#     line. A read is never refused and never asked about. GH_AS_ALLOW_HIDDEN=1 forces.
#     The refusal names an account that is shown, measured the same way:
#     GH_AS_SHOWN_ACCOUNT, jsboige by default. A [bot] login gets none named.
#   Anything else is gh's own exit code. Stdout is gh's stdout; the trace line (and the
#   one warning line, when there is one) goes to stderr. The seat's active account and
#   the caller's environment are untouched; the one gh process runs with GH_TOKEN only
#   (GITHUB_TOKEN is removed).
#
# Limits: bash >= 4 (the case conversions `${var,,}` / `${var^^}`; macOS ships 3.2).
# The identity is asserted against github.com and GH_HOST is not neutralised
# (the final command inherits it); `gh auth token --user` is case-sensitive (the exact
# stored spelling is required, e.g. ALICE does not find alice); the request without a
# token counts against the 60 per hour GitHub grants an IP (a 403 is a warning, never a
# refusal).
#
# Needs gh >= 2.40 (multi-account: `gh auth token --user`) and, for the guard, curl on
# PATH (without it a write runs with the warning). PowerShell sessions use the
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

# --- hidden-account guard (#5494, decision 8003220179) -----------------------
# What a HIDDEN account posts is invisible to the other lanes. Before a command that
# WRITES, GitHub is asked about the account with ONE request without any token.

# Login as a URL segment: [ and ] are percent-encoded (curl would otherwise read them
# as a globbing range); the rest of the login alphabet is URL-safe.
url_login() {
    local encoded="${1//\[/%5B}"
    printf '%s' "${encoded//\]/%5D}"
}

# HTTP status of GET /users/<login> without a token, or 000 when curl is missing, fails
# or answers something else. `-q` comes first: no .curlrc, so no token can reach the
# request from a configuration file. GH_TOKEN is never read by curl.
users_status() {
    local code
    code="$(curl -q -s -o /dev/null -w '%{http_code}' --connect-timeout 5 --max-time 15 \
        "https://api.github.com/users/$(url_login "$1")" 2>/dev/null)" || true
    case "$code" in
        [0-9][0-9][0-9]) printf '%s' "$code" ;;
        *) printf '000' ;;
    esac
}

# `gh <verb> <args...>` with the global options skipped: does this command write?
#   issue|pr + create|comment|close|reopen|edit|review|merge
#   api      + a payload (-f, -F, --field, --raw-field, --input) or a method other
#              than GET (-X, --method). An explicit GET stays a read, payload or not:
#              `gh api -X GET search/issues -f q=...` reads.
# A short flag keeps its value in every form pflag accepts, measured against the real
# gh 2.90 (`gh api --verbose`, no token): `-XPOST` and `-X=POST` both send POST, and
# `-fbody=x`, `-f=body=x` and `-f body=x` all send POST. The payload flags take one
# argument each, separated or attached; a lone `-f` makes gh reject the next word as
# its key (`invalid key`), it never silently reads. `--raw-field GET` is a payload,
# not a method: the only GET that stays a read is the one after -X/--method.
# Everything else (a read, an extension such as `search`) is not a write. `--help`/`-h`
# is never a write either, on any command: measured on the real gh 2.90, it prints the
# local usage without sending a request, even after `-X POST` — so it is not asked about.
is_write_command() {
    local verb method payload=0
    local a
    for a in "$@"; do
        case "$a" in
            --help|-h) return 1 ;;
        esac
    done
    [ $# -ge 1 ] || return 1
    verb="${1,,}"
    shift
    case "$verb" in
        issue|pr)
            [ $# -ge 1 ] || return 1
            case "${1,,}" in
                create|comment|close|reopen|edit|review|merge) return 0 ;;
            esac
            return 1
            ;;
        api)
            method=''
            while [ $# -ge 1 ]; do
                case "$1" in
                    -X|--method)
                        [ $# -ge 2 ] && method="${2^^}"
                        [ $# -ge 2 ] && shift 2 || shift
                        ;;
                    -X?*) method="${1:2}"; shift ;;
                    --method=?*) method="${1#--method=}"; shift ;;
                    -[fF]|--field|--raw-field|--input) payload=1; shift ;;
                    -[fF]?*|--field=*|--raw-field=*|--input=*) payload=1; shift ;;
                    *) shift ;;
                esac
            done
            method="${method^^}"
            if [ -n "${method#=}" ]; then
                [ "${method#=}" != "GET" ]
            else
                [ "$payload" -eq 1 ]
            fi
            ;;
        *) return 1 ;;
    esac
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

# Hidden-account guard (#5494): paid only now, when the command would really run.
# A read never asks. A 404 refuses; any other answer than 200 warns once and runs.
if [ "${GH_AS_ALLOW_HIDDEN:-}" != "1" ] && is_write_command "${probe[@]:$index}"; then
    shown_code="$(users_status "$account")"
    case "$shown_code" in
        200) ;;
        404)
            reason="account '$account' is hidden on GitHub (GET /users/$(url_login "$account") without a token answered 404): what it posts is invisible to the other lanes, so this write would leave no trace for them; nothing was run"
            fallback="${GH_AS_SHOWN_ACCOUNT:-jsboige}"
            if [[ "$account" == *'[bot]' ]]; then
                # The login is an application: "use another account" names nothing useful.
                reason="$reason. GH_AS_ALLOW_HIDDEN=1 forces"
            elif [[ ! "$fallback" =~ ^[A-Za-z0-9][A-Za-z0-9-]*(\[bot\])?$ ]]; then
                reason="$reason. Use an account that is shown instead (none measured: GH_AS_SHOWN_ACCOUNT is not a GitHub login). GH_AS_ALLOW_HIDDEN=1 forces"
            elif [ "$(users_status "$fallback")" = "200" ]; then
                reason="$reason. Use an account that is shown instead, e.g. '$fallback' (GET /users/$(url_login "$fallback") without a token answered 200). GH_AS_ALLOW_HIDDEN=1 forces"
            else
                reason="$reason. Use an account that is shown instead (none measured: GET /users/$(url_login "$fallback") without a token did not answer 200). GH_AS_ALLOW_HIDDEN=1 forces"
            fi
            refuse 65 "$reason"
            ;;
        *)
            echo "[gh-as] WARNING: could not tell whether account '$account' is shown on GitHub (GET /users/$(url_login "$account") without a token answered '$shown_code'); the command runs" >&2
            ;;
    esac
fi

echo "[gh-as] gh $verb as $account (identity asserted by GET /user; the seat's active account is untouched)" >&2

GH_TOKEN="$token" exec env -u GITHUB_TOKEN gh "$@"
