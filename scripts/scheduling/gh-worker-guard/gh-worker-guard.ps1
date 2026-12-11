# gh-worker-guard.ps1 -- decision half of the gh shim of the scheduled Worker (#5206).
#
# The Claude session started by start-claude-worker.ps1 (Invoke-Claude) runs with
# scripts/scheduling/gh-worker-guard/ first on PATH. Its three shims -- `gh.ps1`
# (PowerShell), `gh.cmd` (cmd) and `gh` (Git Bash) -- hand EVERY command here
# before running anything. They judge nothing themselves: a command line that
# two readers cut into different words was measured to slip between a shim that
# routes and a decision that re-reads (`p""r merge 5`, 2026-12-09), so each shim
# has one decision point and this script is it.
#
#   exit 0  allowed -- the shim then runs the real gh itself, with the ORIGINAL
#                     argument text (native pass-through, nothing re-quoted)
#   exit 1  refused -- the reason is on stderr
#
# Refused, and refusing is the default:
#   - gh pr merge, any form: the scheduled Worker never merges. A merge belongs to
#     the interactive or scheduled coordinator (coordinate.md, voie 3).
#   - gh pr review --approve under an identity other than the Worker's own
#     (WORKER_GH_IDENTITY). On 08/12 the Worker approved its own PR under
#     `jsboige`, with the keyring token, then merged it under `myia-ai-01`. Under
#     its own identity GitHub already refuses to approve one's own PR.
#   - the REST and GraphQL forms of the same two gestures, through gh api.
#     A JSON body is judged as GitHub reads it, escapes decoded: `\u0041PPROVE`
#     is `APPROVE` (Convert-GuardJsonEscapes). A merge-queue mutation through
#     GraphQL (enqueuePullRequest) is refused with the merge mutations.
#   - gh alias set / import: an alias is a command gh rewrites out of sight of
#     this guard. (Enable-GhWorkerGuard refuses to start over one that exists.)
#   - an argument list this script would not read the way gh reads it: an empty
#     argument (gh ignores it when it looks for the command and still counts it
#     as a positional one, measured 2026-12-09), a command text out of plain
#     form (gh.cmd), a word carrying a double quote (gh.ps1), a text that ends
#     in a caret (gh.cmd).
#   - anything this script cannot judge: an unknown error, a word after `pr` it
#     has not been taught. `exit 0` is written only at the end of an explicit
#     allowance; a script that dies on the way exits non-zero.
# No other gh command can approve or merge a pull request: it is allowed.
#
# Not covered, by design: gh.exe called by absolute path, or any other client than
# gh; and gh run from inside WSL, which has a PATH of its own, where the shims
# are not (Enable-GhWorkerGuard in start-claude-worker.ps1 tests Git's bash only,
# see Test-GitBashVersion there).
# This is a tripwire on the Worker's normal path, not a sandbox.
#
# Environment (set by Enable-GhWorkerGuard in start-claude-worker.ps1):
#   WORKER_GH_REAL        path of the real gh
#   WORKER_GH_IDENTITY    GitHub login of the Worker's own identity

# Stop: any error of this script is a refusal (see the try/catch at the bottom),
# never a silent way through.
$ErrorActionPreference = 'Stop'

function Stop-GhWorkerGuard([string]$Reason) {
    [Console]::Error.WriteLine("gh-worker-guard (#5206): REFUSED -- $Reason")
    exit 1
}

# How the arguments arrive, by shim. They cannot simply follow the script on the
# command line of powershell.exe: a lone `-` anywhere among them (`gh api ...
# --input -`, the body on stdin) makes powershell.exe -File fail before the
# script runs, closing token or not (measured 2026-12-09, PS 5.1 and 7).
#   gh.cmd  -> GH_GUARD_RAW: the ORIGINAL argument text, the very text the real gh
#              will read when the shim runs it. It is accepted only in plain form
#              (below), the one shape in which every reader of a Windows command
#              line cuts the same words; anything else is refused.
#   gh      -> the arguments themselves (Git Bash hands them to powershell.exe as
#              it would hand them to gh.exe: quotes, backslashes and an empty
#              argument travel intact, measured 2026-12-09), a lone `-` travelling
#              under the name below so that powershell.exe accepts the line.
#   gh.ps1  -> the arguments themselves, in this process, marked by the variable
#              below. There GH_GUARD_RAW is never read: it is the cmd shim's
#              channel, and a value set in the session was measured to decide in
#              its place (2026-12-09: GH_GUARD_RAW=pr view 5, then `gh pr merge 5`
#              ran).
$script:DashToken = 'GH_WORKER_GUARD_DASH_5206'
$script:InProcessVariable = 'GhWorkerGuardInProcess'
# The comment that follows each line of gh.cmd carrying the argument text. Its
# name in a text means the text ended in a caret, which is never legitimate.
$script:CmdEndMarker = 'gh-guard-end-of-arguments'

function Convert-GuardPlainCommandLine([string]$Line) {
    # The words of a command text in plain form, or $null when the text is not.
    # Plain form: words are separated by spaces or tabs, and a word either
    # carries no double quote or is enclosed whole by one pair (so `a"b`, `"a"b`,
    # `"a""b"`, an unterminated quote and a quoted word closing on a backslash
    # are out of form). gh reads a command line by rules of its own -- a quote
    # toggles, backslashes only count before a quote -- so a re-reading here
    # would only ever be a guess at what gh saw.
    # A text with no word at all (a bare gh) comes back as an empty list, not as
    # $null: there is nothing to judge, and nothing to refuse.
    $out = New-Object System.Collections.Generic.List[string]
    $n = $Line.Length
    $i = 0
    while ($i -lt $n) {
        $c = $Line[$i]
        if ($c -eq ' ' -or $c -eq "`t") { $i++; continue }
        if ($c -eq '"') {
            $close = $Line.IndexOf('"', $i + 1)
            if ($close -lt 0) { return $null }
            if ($close -gt $i + 1 -and $Line[$close - 1] -eq '\') { return $null }
            $out.Add($Line.Substring($i + 1, $close - $i - 1))
            $i = $close + 1
            if ($i -lt $n -and $Line[$i] -ne ' ' -and $Line[$i] -ne "`t") { return $null }
            continue
        }
        $start = $i
        while ($i -lt $n -and $Line[$i] -ne ' ' -and $Line[$i] -ne "`t") {
            if ($Line[$i] -eq '"') { return $null }
            $i++
        }
        $out.Add($Line.Substring($start, $i - $start))
    }
    # A hashtable stays one object, whatever its content: the words reach the
    # caller as a list, and an empty list stays empty. Returning the array
    # itself would collapse to $null when empty (indistinguishable from "not in
    # plain form"), and the `,` operator would wrap it once more, so `@(...)`
    # would see one element -- the array -- instead of its words (measured
    # 2026-12-09: `all=[System.String[]] count=1`, and every command passed).
    return @{ Words = $out.ToArray() }
}

function Convert-GuardArguments($Arguments) {
    $out = New-Object System.Collections.Generic.List[string]
    foreach ($a in $Arguments) {
        if ([string]$a -ceq $script:DashToken) { $out.Add('-') } else { $out.Add([string]$a) }
    }
    return $out.ToArray()
}

# Set by gh.ps1 in its own scope; visible here through the scope chain, and
# only from there (the two other shims start this script in a new process).
$inProcess = [bool](Get-Variable -Name $script:InProcessVariable -ValueOnly -ErrorAction SilentlyContinue)
$fromCmd = $false
if ($inProcess) {
    $all = @(Convert-GuardArguments $args)
}
else {
    $rawLine = [Environment]::GetEnvironmentVariable('GH_GUARD_RAW', 'Process')
    if ($null -ne $rawLine) {
        $fromCmd = $true
        $parsed = Convert-GuardPlainCommandLine $rawLine
        if ($null -eq $parsed) {
            Stop-GhWorkerGuard 'the command text is not in plain form (a quote opens or closes inside a word, a quoted word runs into what follows it, or a quote is left open): this guard would not read the arguments the way gh does. Quote each argument whole, or leave the command to the coordinator.'
        }
        $all = @($parsed.Words)
    }
    else {
        $all = @(Convert-GuardArguments $args)
    }
}

# An empty argument: gh leaves it out when it looks for its command and still
# counts it as a positional one, so where this guard reads a hole gh reads a
# place (measured 2026-12-09: `gh pr "" merge --help` parses).
if (@($all | Where-Object { $_ -eq '' }).Count -gt 0) {
    Stop-GhWorkerGuard 'the command carries an empty argument: gh does not read an argument list the way this guard would. Drop it, or leave the command to the coordinator.'
}
# A word carrying a double quote, in the PowerShell shim only: the engine builds
# the command line of the real gh again, and Windows PowerShell 5.1 does not
# carry such a word as it stands (measured 2026-12-09: `x " --approve` reaches
# gh as two arguments, `x` and `--approve`; `--app"rove` as `--approve`). What
# was judged is not what would run.
if ($inProcess -and @($all | Where-Object { $_.Contains('"') }).Count -gt 0) {
    Stop-GhWorkerGuard "an argument carries a double quote and PowerShell would not hand it to gh as it stands. Use single quotes inside the value, or call gh from another shell."
}
if ($fromCmd -and @($all | Where-Object { $_.ToLowerInvariant().EndsWith($script:CmdEndMarker) }).Count -gt 0) {
    Stop-GhWorkerGuard 'the command text ends in a caret: a command line is never written that way. Write it again without it.'
}

# The verbs of `gh pr` that neither merge nor review (gh 2.86.0, `gh pr --help`).
$script:PrOtherVerbs = @('checkout', 'checks', 'close', 'comment', 'create', 'diff', 'edit', 'list', 'lock', 'ready', 'reopen', 'revert', 'status', 'unlock', 'update-branch', 'view')

# Options are skipped wherever they stand, with the value of the ones that take
# one. Before and between commands, gh only knows -R/--repo and --hostname as
# value-taking options, and it accepts them between a command and its verb:
# `gh pr --repo x/y merge 5` runs. So the verb of `pr` is the next word after
# the options, not the second argument.
function Find-GuardWords([string[]]$Arguments) {
    $words = New-Object System.Collections.Generic.List[string]
    $indexes = New-Object System.Collections.Generic.List[int]
    $takesValue = $false
    for ($i = 0; $i -lt $Arguments.Count; $i++) {
        $t = $Arguments[$i]
        if ($takesValue) { $takesValue = $false; continue }
        if ($t.Length -ge 2 -and $t[0] -eq '-') {
            if ($t -eq '-R' -or $t -eq '--repo' -or $t -eq '--hostname') { $takesValue = $true }
            continue
        }
        $words.Add($t)
        $indexes.Add($i)
    }
    return @{ Words = $words.ToArray(); Indexes = $indexes.ToArray() }
}

# `--approve`, `--approve=true`, `-a`; also a group of boolean shorthands that
# holds `a` (`-ac`): pflag reads it as approve + comment.
function Test-ReviewApprove([string[]]$Options) {
    $takesValue = @('-b', '--body', '-F', '--body-file', '-R', '--repo', '--hostname')
    for ($i = 0; $i -lt $Options.Count; $i++) {
        $t = $Options[$i]
        if ($takesValue -contains $t) { $i++; continue }
        if ($t -match '^--approve(=|$)') { return $true }
        if ($t -match '^-([A-Za-z]+)$' -and $Matches[1].Contains('a')) { return $true }
    }
    return $false
}

# The text of a file no larger than 2 MB is added to $Into; $false when there is
# nothing to read (no such file, or a larger one).
function Read-GuardFile([string]$Path, $Into) {
    if ([string]::IsNullOrWhiteSpace($Path) -or -not [System.IO.File]::Exists($Path)) { return $false }
    $info = New-Object System.IO.FileInfo($Path)
    if ($info.Length -gt 2MB) { return $false }
    $Into.Add([System.IO.File]::ReadAllText($Path))
    return $true
}

# Field values handed to gh api; `name=@file` reads its value from a file.
function Get-GuardTexts([string[]]$Values) {
    $out = New-Object System.Collections.Generic.List[string]
    foreach ($v in $Values) {
        if ($null -eq $v) { continue }
        $out.Add([string]$v)
        if ($v -match '=[@](.+)$') {
            $file = $Matches[1]
            if ($file -eq '-') { $script:Unreadable = $true; continue }
            if (-not (Read-GuardFile $file $out)) { $script:Unreadable = $true }
        }
    }
    # No leading comma: the list is written to the pipeline one string at a time.
    # `return ,$array` would come out of `@(Get-GuardTexts ...)` as an array INSIDE
    # the array, and `-join` would turn it into the literal "System.String[]".
    return $out.ToArray()
}

# GitHub reads a JSON body decoded: in a JSON string `\u0041PPROVE` is the
# spelling of `APPROVE` (RFC 8259, section 7). A JSON string knows nine escapes
# -- `\"`, `\\`, `\/`, `\b`, `\f`, `\n`, `\r`, `\t` and `\uXXXX` -- and each is
# decoded once here, as it is there. Measured on 2026-12-09, against this guard
# and not against the server: `{"event":"\u0041PPROVE"}` on a reviews endpoint,
# and `\u006dutation` before a merge mutation, were both allowed.
# Any other character after a backslash is not JSON: the function answers $null,
# and the caller treats the text as one it cannot read. Only a text carrying a
# backslash comes here; the others are judged as they stand.
function Convert-GuardJsonEscapes([string]$Text) {
    # Not JSON: an odd run of backslashes whose last one opens none of the nine
    # escapes (`C:\utils`, `\x41`, `\u00ZZ`, a text ending in a backslash). An
    # even run is a backslash, and what follows it is read as it stands.
    if ([regex]::IsMatch($Text, '(?:^|[^\\])(?:\\\\)*\\(?![\\"/bfnrt]|u[0-9A-Fa-f]{4})')) { return $null }
    return [regex]::Replace($Text, '\\(?:u[0-9A-Fa-f]{4}|[\\"/bfnrt])', [System.Text.RegularExpressions.MatchEvaluator] {
        param($m)
        # No switch: measured on 2026-12-09 under Windows PowerShell 5.1, 25 000
        # escaped newlines took 916 ms through one and 489 ms this way. Each
        # escape costs about 20 microseconds there and 8 under PowerShell 7:
        # 300 000 of them, a body of 4.2 MB, take 6.0 s and 2.5 s.
        $escape = $m.Value[1]
        if ($escape -eq 'u') { return [string][char][Convert]::ToInt32($m.Value.Substring(2, 4), 16) }
        if ($escape -eq 'n') { return [string][char]10 }
        if ($escape -eq 't') { return [string][char]9 }
        if ($escape -eq 'r') { return [string][char]13 }
        if ($escape -eq 'b') { return [string][char]8 }
        if ($escape -eq 'f') { return [string][char]12 }
        return [string]$escape
    })
}

function Test-GuardEndpoint([string]$Endpoint, [string]$Pattern) {
    if ([string]::IsNullOrWhiteSpace($Endpoint)) { return $false }
    $e = $Endpoint
    $q = $e.IndexOf('?')
    if ($q -ge 0) { $e = $e.Substring(0, $q) }
    $e = $e.TrimEnd('/')
    $e = $e -replace '^https?://([a-z0-9.-]+\.)?github\.com(/v3)?/', '/'
    return ($e -imatch $Pattern)
}

# An APPROVE review can be spelled several ways, and `gh api` accepts all of them:
#   -f event=APPROVE            form field, the name is the whole story
#   -f 'event="APPROVE"'        same, value quoted
#   --input file.json           raw JSON body:  "event": "APPROVE"
# The form field is read by NAME; a JSON body, which has no field name to trust,
# falls back to a key/value regex. Deliberately fail-closed: a body that only
# mentions `event: APPROVE` in prose is refused too.
function Test-ApproveEvent([string[]]$Values) {
    foreach ($v in $Values) {
        $s = [string]$v
        $m = [regex]::Match($s, '(?i)^event\s*=\s*(.*)$')
        if ($m.Success) {
            if ($m.Groups[1].Value -match '^[\s\\"'']*APPROVE\b') { return $true }
            continue
        }
        # A key may close with a quote before its colon:  "event": "APPROVE"
        if ($s -match '(?i)\bevent\b[\s\\"'']*:[\s\\"'']*APPROVE\b') { return $true }
    }
    return $false
}

try {
    $found = Find-GuardWords $all
    $words = @($found.Words)
    $indexes = @($found.Indexes)
    if ($words.Count -lt 1) { exit 0 }
    $sub = $words[0]
    $verb = ''
    if ($words.Count -ge 2) { $verb = $words[1] }

    # --- gh pr -------------------------------------------------------------------

    if ($sub -eq 'pr') {
        if ($verb -eq '' -or $script:PrOtherVerbs -contains $verb) { exit 0 }
        if ($verb -ne 'merge' -and $verb -ne 'review') {
            Stop-GhWorkerGuard "unknown word '$verb' after gh pr: either a verb this guard has not been taught, or the value of an option it does not know. Teach scripts/scheduling/gh-worker-guard/gh-worker-guard.ps1 the verbs of this gh version."
        }
        if ($verb -eq 'merge') {
            Stop-GhWorkerGuard "the scheduled Worker does not merge pull requests (gh pr merge). Leave the merge to the coordinator (coordinate.md, voie 3) or to another owner."
        }

        # gh pr review --approve: only under the Worker's own identity.
        $options = @()
        if ($indexes.Count -ge 2 -and $indexes[1] + 1 -le $all.Count - 1) {
            $options = @($all[$indexes[1]..($all.Count - 1)] | Select-Object -Skip 1)
        }
        if (-not (Test-ReviewApprove $options)) { exit 0 }
        $own = [Environment]::GetEnvironmentVariable('WORKER_GH_IDENTITY', 'Process')
        $real = [Environment]::GetEnvironmentVariable('WORKER_GH_REAL', 'Process')
        if ([string]::IsNullOrWhiteSpace($own)) {
            Stop-GhWorkerGuard "gh pr review --approve: WORKER_GH_IDENTITY is not set, the identity of this session is unknown. The Worker approves nothing under an unknown identity."
        }
        if ([string]::IsNullOrWhiteSpace($real) -or -not (Test-Path -LiteralPath $real)) {
            Stop-GhWorkerGuard "gh pr review --approve: WORKER_GH_REAL is not set, the identity gh would use cannot be read. The Worker approves nothing under an unknown identity."
        }
        # A native command writing to stderr is an error record in PowerShell 5.1;
        # a warning of gh must not read as a failure, so this call runs with
        # errors continued and its EXIT CODE decides.
        $login = @()
        $code = 1
        $ErrorActionPreference = 'Continue'
        try {
            $login = @(& $real api user --jq .login 2>$null)
            $code = $LASTEXITCODE
        } catch {
            $code = 1
        }
        $ErrorActionPreference = 'Stop'
        $name = ([string]($login | Select-Object -First 1)).Trim()
        if ($null -eq $code -or $code -ne 0 -or -not $name) {
            Stop-GhWorkerGuard "gh pr review --approve: the identity gh would use could not be read (gh api user failed). Refused by default; retry, or leave the approval to the coordinator."
        }
        if ($name -ine $own.Trim()) {
            Stop-GhWorkerGuard "gh pr review --approve would run under '$name', not under the Worker's own identity ('$($own.Trim())'). The Worker approves nothing under another identity; leave the approval to the coordinator."
        }
        exit 0
    }

    # --- gh api: the REST and GraphQL forms of the same two gestures ----------------

    if ($sub -eq 'api') {
        $optsWithValue = @('-X', '--method', '-f', '--raw-field', '-F', '--field', '--input', '-H', '--header', '--cache', '-t', '--template', '-q', '--jq', '--hostname')
        $method = 'GET'
        $methodGiven = $false
        $writes = $false
        $candidates = New-Object System.Collections.Generic.List[string]
        $fieldValues = New-Object System.Collections.Generic.List[string]
        $inputValues = New-Object System.Collections.Generic.List[string]
        # gh api has no verb: everything after `api` is an option or the endpoint.
        for ($i = $indexes[0] + 1; $i -lt $all.Count; $i++) {
            $t = $all[$i]
            if ($t.Length -ge 2 -and $t[0] -eq '-') {
                $name = $t
                $value = $null
                $hasValue = $false
                if ($t.StartsWith('--')) {
                    $eq = $t.IndexOf('=')
                    if ($eq -gt 0) { $name = $t.Substring(0, $eq); $value = $t.Substring($eq + 1); $hasValue = $true }
                }
                elseif ($t.Length -gt 2) {
                    $name = $t.Substring(0, 2)
                    $value = $t.Substring(2)
                    $hasValue = $true
                }
                if ($optsWithValue -contains $name) {
                    if (-not $hasValue -and $i + 1 -lt $all.Count) { $i++; $value = $all[$i] }
                    switch -Regex ($name) {
                        '^(-X|--method)$' { $method = ([string]$value).Trim().ToUpper(); $methodGiven = $true }
                        '^(-f|--raw-field|-F|--field)$' { $writes = $true; $fieldValues.Add([string]$value) }
                        '^--input$' { $writes = $true; $inputValues.Add([string]$value) }
                    }
                }
                continue
            }
            $candidates.Add($t)
        }
        if (-not $methodGiven -and $writes) { $method = 'POST' }

        $isReviews = $false
        $isMerge = $false
        $isGraphql = $false
        foreach ($c in $candidates) {
            if (Test-GuardEndpoint $c '(^|/)pulls/(\d+|\{[^}]+\})/reviews(/(\d+|\{[^}]+\}))?(/events)?$') { $isReviews = $true }
            # The merge endpoint, the auto-merge switch, and the branch merge
            # (how a pull request head lands on main without `gh pr merge`).
            if (Test-GuardEndpoint $c '(^|/)pulls/(\d+|\{[^}]+\})/(merge|auto-merge)$') { $isMerge = $true }
            if (Test-GuardEndpoint $c '^/?repos/[^/]+/[^/]+/merges$') { $isMerge = $true }
            if (Test-GuardEndpoint $c '(^|/)graphql$') { $isGraphql = $true }
        }
        if (-not ($isReviews -or $isMerge -or $isGraphql)) { exit 0 }

        $script:Unreadable = $false
        $inputTexts = New-Object System.Collections.Generic.List[string]
        foreach ($inputValue in $inputValues) {
            if ($inputValue -eq '-') { $script:Unreadable = $true; continue }
            if (-not (Read-GuardFile $inputValue $inputTexts)) { $script:Unreadable = $true }
        }
        $values = @(Get-GuardTexts $fieldValues.ToArray())

        # What GitHub reads decides, and it reads two kinds of text differently:
        #   -f / -F name=value, and name=@file   gh builds the JSON around the
        #                                        value itself, so GitHub reads the
        #                                        value as it stands. It is judged
        #                                        as it stands, and decoded too
        #                                        when it can be, which can only
        #                                        add a refusal;
        #   --input file                         the body itself, JSON. GitHub
        #                                        decodes its escapes, so the text
        #                                        is judged as it stands AND
        #                                        decoded. A backslash that opens
        #                                        no JSON escape makes it a body
        #                                        this guard cannot read.
        $judged = New-Object System.Collections.Generic.List[string]
        foreach ($value in $values) {
            $s = [string]$value
            $judged.Add($s)
            if (-not $s.Contains('\')) { continue }
            $decoded = Convert-GuardJsonEscapes $s
            if ($null -ne $decoded) { $judged.Add($decoded) }
        }
        foreach ($inputText in $inputTexts) {
            $s = [string]$inputText
            $judged.Add($s)
            if (-not $s.Contains('\')) { continue }
            $decoded = Convert-GuardJsonEscapes $s
            if ($null -eq $decoded) { $script:Unreadable = $true } else { $judged.Add($decoded) }
        }

        if ($isMerge -and $method -ne 'GET') {
            Stop-GhWorkerGuard "gh api on a merge endpoint ($method): the scheduled Worker does not merge pull requests. Leave the merge to the coordinator."
        }
        if ($isReviews -and ($method -eq 'POST' -or $method -eq 'PUT')) {
            if (Test-ApproveEvent $judged.ToArray()) {
                Stop-GhWorkerGuard "gh api would submit an APPROVE review: the scheduled Worker approves nothing through the REST API. Use gh pr review --approve under your own identity, or leave the approval to the coordinator."
            }
            if ($script:Unreadable) {
                Stop-GhWorkerGuard "gh api on a pull request reviews endpoint with a body the guard cannot read (stdin, a missing or oversized file, or a body that is not JSON): refused by default. Pass the review as -f event=..., or leave the approval to the coordinator."
            }
        }
        if ($isGraphql) {
            # Measured on the live schema on 2026-12-09 (272 mutations): the
            # mutations whose name holds `merge` or `queue` are mergePullRequest,
            # mergeBranch, enablePullRequestAutoMerge, disablePullRequestAutoMerge,
            # enablePullRequestAgentMerge, disablePullRequestAgentMerge,
            # enqueuePullRequest, dequeuePullRequest, and abortQueuedMigrations.
            # The last one aborts a repository migration: it is not a pull request
            # path, and it is refused with the others, since its name carries
            # `Queue` and the Worker has no call to run it. A review carrying an
            # approval goes through addPullRequestReview or submitPullRequestReview,
            # with the event APPROVED. There is no approvePullRequest mutation.
            # The patterns read the SHAPE rather than the names -- a called field
            # whose name holds `merge` or `queue` in any case; a called pull
            # request review field, with the APPROVE(D) event -- so a mutation of
            # either family added since is caught as well. A merge path named
            # with neither word would not be: the list above is what is measured.
            # Only a mutation is read: a query cannot merge, and it may read
            # `mergeStateStatus` or `mergeCommit`.
            # Between a called field's name and its parenthesis GraphQL ignores
            # whitespace and `#` comments (the byte order mark too); both are
            # accepted here. That is a reading of the grammar, not a measurement
            # of GitHub's parser. Each pattern is written to read a text once:
            # a long name before the word looked for must not cost a growing time.
            $isMutation = [bool](@($judged | Where-Object { $_ -cmatch '(^|[^A-Za-z0-9_])mutation([^A-Za-z0-9_]|$)' }).Count -ge 1)
            if ($isMutation) {
                $joined = @($judged) -join "`n"
                if ($joined -cmatch '\b(?=[A-Za-z0-9_]*(?i:merge|queue))[A-Za-z0-9_]*(?:[\s\uFEFF]|\#[^\r\n]*(?:\r\n|\r|\n|$))*\(') {
                    Stop-GhWorkerGuard "gh api graphql carries a merge or a merge-queue mutation: the scheduled Worker does not merge pull requests, nor line one up for it. Leave it to the coordinator."
                }
                if ($joined -cmatch '\b(?=[A-Za-z0-9_]*PullRequestReview)[A-Za-z0-9_]*(?:[\s\uFEFF]|\#[^\r\n]*(?:\r\n|\r|\n|$))*\(' -and $joined -cmatch '(^|[^A-Za-z0-9_])APPROVE(D?)([^A-Za-z0-9_]|$)') {
                    Stop-GhWorkerGuard "gh api graphql carries a pull request review with the APPROVED event: the scheduled Worker approves nothing through the GraphQL API. Leave the approval to the coordinator."
                }
            }
            if ($script:Unreadable) {
                Stop-GhWorkerGuard "gh api graphql with a body the guard cannot read (stdin, a missing or oversized file, or a body that is not JSON): refused by default. Pass the query as -f query=..., or leave it to the coordinator."
            }
        }
        exit 0
    }

    # --- gh alias: gh rewrites an alias before it runs anything ---------------------

    if ($sub -eq 'alias') {
        if ($verb -eq 'list' -or $verb -eq 'delete') { exit 0 }
        Stop-GhWorkerGuard "gh alias ${verb}: an alias is a command gh rewrites itself, out of sight of this guard, so the Worker creates none. A merge or an approval goes through its full command, where it is refused."
    }

    # No other gh command can approve or merge a pull request: it runs.
    exit 0
}
catch {
    Stop-GhWorkerGuard "the guard could not judge the command ($($_.Exception.Message)): refused by default."
}

Stop-GhWorkerGuard "the guard reached the end of its script without a decision: refused by default."
