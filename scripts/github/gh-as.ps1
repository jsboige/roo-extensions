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
      - gh not found: exit 127.
    Anything else is gh's own exit code. Stdout is gh's stdout; the single trace line
    goes to stderr. The seat's active account and the caller's environment are
    untouched (GH_TOKEN and GITHUB_TOKEN are restored on every exit); the one gh process
    runs with GH_TOKEN only (GITHUB_TOKEN is removed).

    Limits: the identity is asserted against github.com and GH_HOST is not neutralised
    (the final command inherits it); `gh auth token --user` is case-sensitive (the exact
    stored spelling is required, e.g. ALICE does not find alice).

    Needs gh >= 2.40 (multi-account: `gh auth token --user`). Bash sessions use the
    sibling gh-as.sh, same contract.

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
