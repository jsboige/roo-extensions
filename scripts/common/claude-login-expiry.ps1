<#
.SYNOPSIS
    Claude Code login expiry -- read the date ahead of the stop (#5484).

.DESCRIPTION
    #3169 looked for an error in the traces AFTER the seat had died. The stop that
    killed 11 ai-01 sessions on 14/12 and web1's scheduled run on 17/12 says
    "this login reached its time limit and cannot be renewed" -- a date the file
    states in advance. Read that date, print it, warn under 7 days, never block.

    Secrets discipline (decision ai-01, 23/12): exactly ONE field is read,
    claudeAiOauth.refreshTokenExpiresAt, and it travels as a DATE. The document is
    walked by key name, no other property is selected, no error message quotes a
    value, and a decoy secret sitting next to the field cannot reach the output.
    The path is a PARAMETER (default: ~/.claude/.credentials.json), so a test can
    point the read at a fixture and never open the real file.
    Invariants: scripts/testing/unit/executor-preflight-login-expiry.Tests.ps1.
#>

$script:claudeLoginExpiryWarnDays = 7
$script:claudeCredentialsFileName = '.credentials.json'

function Get-ClaudeLoginExpiry {
    <#
    .SYNOPSIS
        Reads only claudeAiOauth.refreshTokenExpiresAt and returns its date.
    .DESCRIPTION
        Never throws. Nothing of the file reaches the caller beyond that date.
    .OUTPUTS
        hashtable: state ('dated' | 'no-date' | 'absent' | 'unreadable'),
        expiresOn ([datetimeoffset] UTC or $null), daysLeft ([int] or $null).
    #>
    param(
        [string]$Path = (Join-Path $HOME (Join-Path '.claude' $script:claudeCredentialsFileName)),
        [datetimeoffset]$Now = [datetimeoffset]::UtcNow
    )

    $result = @{ state = 'absent'; expiresOn = $null; daysLeft = $null }
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $result }

    $document = $null
    try {
        $document = Get-Content -LiteralPath $Path -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
    } catch {
        # The cause is deliberately not reported: a JSON parser names the text it
        # choked on, which here would be a line of the seat's tokens.
        $result.state = 'unreadable'
        return $result
    }

    $raw = $null
    if ($null -ne $document.PSObject -and $document.PSObject.Properties.Name -contains 'claudeAiOauth') {
        $oauth = $document.claudeAiOauth
        if ($null -ne $oauth.PSObject -and $oauth.PSObject.Properties.Name -contains 'refreshTokenExpiresAt') {
            $raw = $oauth.refreshTokenExpiresAt
        }
    }
    if ($null -eq $raw -or "$raw" -eq '') { $result.state = 'no-date'; return $result }

    # Milliseconds since the Unix epoch (the shape measured on web1, 23/12: a
    # 13-digit integer). Seconds and an ISO-8601 string are accepted too, so a
    # change of writer does not turn the probe into a silent 'no-date'. Anything
    # else is 'no-date' -- never "fine".
    $expires = $null
    try {
        if ($raw -is [datetimeoffset]) {
            $expires = $raw
        } elseif ($raw -is [datetime]) {
            # A parser that already read a date: "Z" is gone, the writer's clock is UTC.
            $expires = [datetimeoffset]::new($raw, [TimeSpan]::Zero)
        } elseif ($raw -is [string] -and $raw -notmatch '^\d+$') {
            $expires = [datetimeoffset]::Parse($raw, [Globalization.CultureInfo]::InvariantCulture)
        } else {
            [double]$number = 0.0
            if ([double]::TryParse([string]$raw, [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$number)) {
                if ($number -gt 1e11) { $expires = [datetimeoffset]::FromUnixTimeMilliseconds([long]$number) }
                else { $expires = [datetimeoffset]::FromUnixTimeSeconds([long]$number) }
            }
        }
    } catch {
        $expires = $null
    }
    if ($null -eq $expires) { $result.state = 'no-date'; return $result }

    $result.state = 'dated'
    $result.expiresOn = $expires.ToUniversalTime()
    # Floored: a login with 6 d 23 h left is announced as 6 days, so the warning
    # never fires later than the threshold.
    $result.daysLeft = [int][math]::Floor(($expires - $Now).TotalDays)
    return $result
}

function Format-ClaudeLoginExpiry {
    <#
    .SYNOPSIS
        Renders the probe as one line for the pre-flight output. Never throws.
    .DESCRIPTION
        Lines carrying [LOGIN-EXPIRY] are the ones the pre-flight emits as
        warnings: under the threshold, already expired, or unknown. Every other
        state says what it knows and never says "fine".
    #>
    param(
        [hashtable]$Probe,
        [int]$WarnDays = $script:claudeLoginExpiryWarnDays
    )

    if ($null -eq $Probe) {
        return '[executor-preflight][LOGIN-EXPIRY] login expiry probe returned nothing: UNKNOWN (#5484).'
    }
    switch ($Probe.state) {
        'dated' {
            $when = $Probe.expiresOn.ToString('yyyy-MM-dd HH:mm', [Globalization.CultureInfo]::InvariantCulture) + 'Z'
            $days = [int]$Probe.daysLeft
            if ($days -lt 0) {
                return "[executor-preflight][LOGIN-EXPIRY] the Claude login of this seat reached its time limit on $when ($days day(s) left). Long sessions stop and scheduled runs die at startup: /login is INTERACTIVE-ONLY, then run the pre-flight again (#5484)."
            }
            if ($days -lt $WarnDays) {
                return "[executor-preflight][LOGIN-EXPIRY] the Claude login of this seat stops renewing on $when ($days day(s) left, threshold $WarnDays). Relay [WARN] on the workspace dashboard so the user signs in (/login, INTERACTIVE-ONLY) before the stop: long sessions stop and scheduled runs die at startup (#5484)."
            }
            return "[executor-preflight][LOGIN-DATE] the Claude login of this seat stops renewing on $when ($days day(s) left; warning under $WarnDays day(s), #5484)."
        }
        'no-date' {
            return '[executor-preflight][LOGIN-DATE] no login date on this seat: claudeAiOauth.refreshTokenExpiresAt is absent or unreadable as a date (key-based login, or a shape this probe does not know). The stop cannot be read ahead here (#5484).'
        }
        'absent' {
            return '[executor-preflight][LOGIN-DATE] no login date on this seat: ~/.claude/.credentials.json is absent. The stop cannot be read ahead here (#5484).'
        }
        'unreadable' {
            return '[executor-preflight][LOGIN-EXPIRY] ~/.claude/.credentials.json could not be read or parsed (no value quoted). Login expiry is UNKNOWN: the seat can still stop without warning (#5484).'
        }
        default {
            return "[executor-preflight][LOGIN-EXPIRY] login expiry probe state '$($Probe.state)' is not handled: UNKNOWN (#5484)."
        }
    }
}

# The transcripts probe of #3169 sees one message; the two stops of #5484 carry
# another one. The discriminator (isApiErrorMessage on the same line) is kept, so
# a dashboard citation of the text still does not count. The pre-flight builds
# its pattern from its own #3169 base: the #3169 text lives in ONE place.
$script:claudeLoginLimitMessage = 'this login reached its time limit and cannot be renewed'

function New-OAuthExpiryPattern {
    <#
    .SYNOPSIS
        The #3169 discriminator plus the login-time-limit message of #5484,
        both field orders, same discriminator.
    #>
    param([Parameter(Mandatory = $true)][string]$BasePattern)
    return '(?:' + $BasePattern + ')|(?:' + $script:claudeLoginLimitMessage + '.*isApiErrorMessage":true|isApiErrorMessage":true.*' + $script:claudeLoginLimitMessage + ')'
}
