<#
.SYNOPSIS
    Run ONE gh command under a GIVEN account, without switching the seat (#5533).

.DESCRIPTION
    Every session of a seat shares one active gh account (hosts.yml), and
    `gh auth switch` rewrites it for all of them: a lane that switches makes its
    neighbours fail or act under the wrong account (ai-01, 19/12: private repos
    answered 404 for seven minutes after a neighbouring session switched the seat).

    This wrapper replaces the switch. It reads the STORED token of the asked account
    (`gh auth token --user X` leaves the active account alone), asserts the identity
    that token resolves to, then runs gh with that token in ITS environment only.

    Contract:
      - the token lives in one variable and in the environment of the one gh process:
        never printed, never logged, never on a command line;
      - `gh auth ...` is refused here (exit 64), also after leading global options
        (`--hostname x`, `--hostname=x`, `-R x`, `--repo x`, `--`): the wrapper replaces
        the switch, it never serves a token;
      - an account name outside the GitHub login alphabet is refused (exit 64) before
        any call and before it reaches a message;
      - no stored credential for the account: exit 2, nothing run;
      - the identity cannot be asserted, or is not the asked account: exit 3, nothing run;
      - gh not found: exit 127;
      - a command that WRITES under an account GitHub hides (#5494): exit 65, nothing run.
        What a hidden account posts is invisible to the other lanes. Before a write
        (`issue|pr` with create|comment|close|reopen|edit|review|merge, `api` with a
        payload or a method other than GET) the account is asked about with ONE request
        without any token, GET /users/<account>: 404 -> refused, 200 -> the command runs,
        any other answer (no network included) -> the command runs, with ONE warning
        line. A read is never refused and never asked about. GH_AS_ALLOW_HIDDEN=1 forces.
        The refusal names an account that is shown, measured the same way:
        GH_AS_SHOWN_ACCOUNT, jsboige by default. A [bot] login gets none named.
    Anything else is gh's own exit code. Stdout is gh's stdout; the trace line (and the
    one warning line, when there is one) goes to stderr. The seat's active account and
    the caller's environment are untouched (GH_TOKEN and GITHUB_TOKEN are restored on
    every exit); the one gh process runs with GH_TOKEN only (GITHUB_TOKEN is removed).

    Limits: the identity is asserted against github.com and GH_HOST is not neutralised
    (the final command inherits it); `gh auth token --user` is case-sensitive (the exact
    stored spelling is required, e.g. ALICE does not find alice); the request without a
    token counts against the 60 per hour GitHub grants an IP (a 403 is a warning, never
    a refusal).

    Needs gh >= 2.40 (multi-account: `gh auth token --user`) and, for the guard, curl on
    PATH (without it a write runs with the warning). Bash sessions use the sibling
    gh-as.sh, same contract.

.PARAMETER Account
    The GitHub login the command must run as. The account must be stored in the gh
    configuration of the seat (`gh auth status` lists it); it is never made active.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/github/gh-as.ps1 `
        -Account myia-ai-01 pr review 5606 --repo jsboige/roo-extensions --approve `
        --body-file "$TEMP/review.md"

.EXAMPLE
    & scripts/github/gh-as.ps1 -Account jsboige api user --jq .login

.NOTES
    The remaining arguments are handed to gh as received.
#>

param([string]$Account)

# A stderr line of a native command redirected with 2>$null is TERMINATING under
# ErrorActionPreference = Stop in Windows PowerShell 5.1 (#3731): the reads below
# must stay non-fatal, so the preference is reset for this script only.
$ErrorActionPreference = 'Continue'

$ghArgs = @($args)
# A leading `--` (end of parameters) is the caller's, not gh's.
if ($ghArgs.Count -gt 0 -and "$($ghArgs[0])" -ceq '--') { $ghArgs = @($ghArgs | Select-Object -Skip 1) }

function Refuse([int]$Code, [string]$Reason) {
    [Console]::Error.WriteLine("[gh-as] REFUSED ($Code): $Reason")
    exit $Code
}

$savedGhToken = [Environment]::GetEnvironmentVariable('GH_TOKEN', 'Process')
$savedGithubToken = [Environment]::GetEnvironmentVariable('GITHUB_TOKEN', 'Process')

function Restore-CallerEnvironment {
    [Environment]::SetEnvironmentVariable('GH_TOKEN', $script:savedGhToken, 'Process')
    [Environment]::SetEnvironmentVariable('GITHUB_TOKEN', $script:savedGithubToken, 'Process')
}

# --- hidden-account guard (#5494, decision 8003220179) -----------------------
# What a HIDDEN account posts is invisible to the other lanes. Before a command that
# WRITES, GitHub is asked about the account with ONE request without any token.

function ConvertTo-UrlLogin([string]$Login) {
    # [ and ] are percent-encoded; the rest of the login alphabet is URL-safe.
    return $Login.Replace('[', '%5B').Replace(']', '%5D')
}

function Get-UsersStatus([string]$Login) {
    # HTTP status of GET /users/<login> without a token, or '000' when curl is missing,
    # fails or answers something else. `-q` comes first: no .curlrc, so no token can
    # reach the request from a configuration file. GH_TOKEN is never read by curl.
    # curl is resolved as an application or a script, never as the `curl` alias of
    # Windows PowerShell 5.1 (Invoke-WebRequest).
    $curl = Get-Command curl -CommandType Application, ExternalScript -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $curl) { return '000' }
    $sink = if ($env:OS -eq 'Windows_NT') { 'NUL' } else { '/dev/null' }
    $url = "https://api.github.com/users/$(ConvertTo-UrlLogin $Login)"
    $lines = @()
    try { $lines = @(& $curl.Source -q -s -o $sink -w '%{http_code}' --connect-timeout 5 --max-time 15 $url 2>$null) }
    catch { return '000' }
    $code = if ($lines.Count -gt 0) { "$($lines[-1])".Trim() } else { '' }
    if ($code -match '^\d{3}$') { return $code }
    return '000'
}

function Test-WriteCommand([string[]]$CommandArgs) {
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
    if (-not $CommandArgs -or $CommandArgs.Count -eq 0) { return $false }
    if ($CommandArgs -contains '--help' -or $CommandArgs -contains '-h') { return $false }
    $verb = "$($CommandArgs[0])"
    $rest = @($CommandArgs | Select-Object -Skip 1)
    if ($verb -ieq 'issue' -or $verb -ieq 'pr') {
        return ($rest.Count -gt 0 -and "$($rest[0])" -iin @('create', 'comment', 'close', 'reopen', 'edit', 'review', 'merge'))
    }
    if ($verb -ine 'api') { return $false }
    $method = ''
    $payload = $false
    $i = 0
    while ($i -lt $rest.Count) {
        $arg = "$($rest[$i])"
        if ($arg -ceq '-X' -or $arg -ceq '--method') {
            if ($i + 1 -lt $rest.Count) { $method = "$($rest[$i + 1])" }
            $i += 2
        }
        elseif ($arg -match '^-X(?<m>.+)$') { $method = $Matches['m']; $i++ }
        elseif ($arg -match '^--method=(?<m>.+)$') { $method = $Matches['m']; $i++ }
        elseif ($arg -match '^-[fF](.*)$' -or $arg -match '^--(field|raw-field|input)(=.*)?$') { $payload = $true; $i++ }
        else { $i++ }
    }
    $method = $method.TrimStart('=').ToUpperInvariant()
    if ($method) { return $method -ne 'GET' }
    return $payload
}

if (-not $Account -or $ghArgs.Count -eq 0) {
    [Console]::Error.WriteLine("usage: gh-as.ps1 -Account <login> <gh args...>   (gh >= 2.40)")
    Refuse 64 'an account and a gh command are both required; nothing was run.'
}

# GitHub logins: letters, digits, hyphens, optional [bot] suffix. Anything else (empty,
# option, space, newline, command substitution) is refused before the name reaches gh
# or a message.
if ($Account -notmatch '^[A-Za-z0-9][A-Za-z0-9-]*(\[bot\])?$') {
    Refuse 64 'the account name is not a GitHub login; nothing was run.'
}

# Skip the global options gh accepts before the command word, so `auth` cannot hide
# behind one (`--hostname x`, `--hostname=x`, `-R x`, `--repo x`, `--`).
$probe = 0
while ($probe -lt $ghArgs.Count) {
    $arg = "$($ghArgs[$probe])"
    if ($arg -ceq '--') { $probe += 1; continue }
    if ($arg -in @('--hostname', '--repo', '-R')) { $probe += 2; continue }
    if ($arg -match '^(--hostname|--repo|-R)=') { $probe += 1; continue }
    if ($arg.StartsWith('-')) { $probe += 1; continue }
    break
}
$verb = if ($probe -lt $ghArgs.Count) { "$($ghArgs[$probe])" } else { '' }
if ($verb -ieq 'auth') {
    Refuse 64 "`gh auth ...` does not go through gh-as: it replaces the switch and never serves a token; nothing was run."
}

if (-not (Get-Command gh -ErrorAction SilentlyContinue)) {
    Refuse 127 'gh not found on PATH; nothing was run.'
}

# The read goes to the STORED credentials, whatever the caller's environment holds.
try {
    [Environment]::SetEnvironmentVariable('GH_TOKEN', $null, 'Process')
    [Environment]::SetEnvironmentVariable('GITHUB_TOKEN', $null, 'Process')
    $tokenLines = @(& gh auth token --user $Account 2>$null)
    $tokenExit = $LASTEXITCODE
}
finally { Restore-CallerEnvironment }

$token = if ($tokenExit -eq 0 -and $tokenLines.Count -gt 0) { "$($tokenLines[-1])".Trim() } else { '' }
$tokenLines = $null
if ($tokenExit -ne 0 -or -not $token) {
    $token = $null
    Refuse 2 "no stored credential for account '$Account' (gh auth token exit $tokenExit); nothing was run."
}

try {
    [Environment]::SetEnvironmentVariable('GH_TOKEN', $token, 'Process')
    [Environment]::SetEnvironmentVariable('GITHUB_TOKEN', $null, 'Process')
    $loginLines = @(& gh api user --jq .login 2>$null)
    $loginExit = $LASTEXITCODE
}
finally { Restore-CallerEnvironment }

$login = if ($loginExit -eq 0 -and $loginLines.Count -gt 0) { "$($loginLines[-1])".Trim() } else { '' }
if ($loginExit -ne 0 -or -not $login) {
    Refuse 3 "the identity of account '$Account' could not be asserted (gh api user exit $loginExit); nothing was run."
}
# GitHub logins are case-insensitive.
if (-not [string]::Equals($login, $Account, [StringComparison]::OrdinalIgnoreCase)) {
    Refuse 3 "the stored token of '$Account' resolves to '$login'; nothing was run."
}

# Hidden-account guard (#5494): paid only now, when the command would really run.
# A read never asks. A 404 refuses; any other answer than 200 warns once and runs.
if ($env:GH_AS_ALLOW_HIDDEN -ne '1' -and (Test-WriteCommand @($ghArgs | Select-Object -Skip $probe))) {
    $status = Get-UsersStatus $Account
    if ($status -eq '404') {
        $reason = "account '$Account' is hidden on GitHub (GET /users/$(ConvertTo-UrlLogin $Account) without a token answered 404): what it posts is invisible to the other lanes, so this write would leave no trace for them; nothing was run"
        $fallback = if ($env:GH_AS_SHOWN_ACCOUNT) { "$($env:GH_AS_SHOWN_ACCOUNT)" } else { 'jsboige' }
        if ($Account -match '\[bot\]$') {
            # The login is an application: "use another account" names nothing useful.
        }
        elseif ($fallback -notmatch '^[A-Za-z0-9][A-Za-z0-9-]*(\[bot\])?$') {
            $reason += '. Use an account that is shown instead (none measured: GH_AS_SHOWN_ACCOUNT is not a GitHub login)'
        }
        elseif ((Get-UsersStatus $fallback) -eq '200') {
            $reason += ". Use an account that is shown instead, e.g. '$fallback' (GET /users/$(ConvertTo-UrlLogin $fallback) without a token answered 200)"
        }
        else {
            $reason += ". Use an account that is shown instead (none measured: GET /users/$(ConvertTo-UrlLogin $fallback) without a token did not answer 200)"
        }
        $token = $null
        Refuse 65 "$reason. GH_AS_ALLOW_HIDDEN=1 forces"
    }
    elseif ($status -ne '200') {
        [Console]::Error.WriteLine("[gh-as] WARNING: could not tell whether account '$Account' is shown on GitHub (GET /users/$(ConvertTo-UrlLogin $Account) without a token answered '$status'); the command runs")
    }
}

[Console]::Error.WriteLine("[gh-as] gh $verb as $Account (identity asserted by GET /user; the seat's active account is untouched)")

$code = 1
try {
    [Environment]::SetEnvironmentVariable('GH_TOKEN', $token, 'Process')
    [Environment]::SetEnvironmentVariable('GITHUB_TOKEN', $null, 'Process')
    & gh @ghArgs
    $code = $LASTEXITCODE
}
finally {
    Restore-CallerEnvironment
    $token = $null
}

exit $code
