<#
.SYNOPSIS
    Guards the pre-flight Claude login probe (#5484).

.DESCRIPTION
    Behavioral: Get-ClaudeLoginExpiry on fixture files (6 days left, 30 days
    left, already expired, field absent, file absent, unreadable file), and the
    trace pattern built from the real pre-flight for the message of the two
    stops. Fixtures only: the seat's credentials file is never opened.
#>
Describe 'Pre-flight Claude login expiry (#5484)' {
    BeforeAll {
        $script:repo = (& git -C $PSScriptRoot rev-parse --show-toplevel).Trim()
        . (Join-Path $script:repo 'scripts/common/claude-login-expiry.ps1')
        $script:now = [datetimeoffset]::Parse('2026-12-23T20:00:00Z')
        $script:tmp = Join-Path ([IO.Path]::GetTempPath()) ('login-expiry-' + [guid]::NewGuid().ToString('n'))
        New-Item -ItemType Directory -Path $script:tmp -Force | Out-Null
    }
    AfterAll {
        Remove-Item -LiteralPath $script:tmp -Recurse -Force -ErrorAction SilentlyContinue
    }

    It '6 days left warns with the date, never blocks' {
        $at = $script:now.AddDays(6).AddHours(-3)
        $path = Join-Path $script:tmp 'six.json'
        [IO.File]::WriteAllText($path, (@{ claudeAiOauth = @{ accessToken = 'DECOY-ACCESS'; refreshTokenExpiresAt = $at.ToUnixTimeMilliseconds() } } | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
        $probe = Get-ClaudeLoginExpiry -Path $path -Now $script:now
        $probe.state | Should -Be 'dated'
        $probe.daysLeft | Should -Be 5
        $line = Format-ClaudeLoginExpiry -Probe $probe
        $line | Should -Match '\[LOGIN-EXPIRY\]'
        $line | Should -Match ([regex]::Escape($at.ToString('yyyy-MM-dd HH:mm', [Globalization.CultureInfo]::InvariantCulture)))
        $line | Should -Not -Match 'exit [1-9]'
        $line | Should -Not -Match 'DECOY'
    }

    It '30 days left prints the date without a warning' {
        $path = Join-Path $script:tmp 'thirty.json'
        [IO.File]::WriteAllText($path, (@{ claudeAiOauth = @{ refreshTokenExpiresAt = $script:now.AddDays(30).AddHours(-3).ToUnixTimeMilliseconds() } } | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
        $probe = Get-ClaudeLoginExpiry -Path $path -Now $script:now
        $probe.daysLeft | Should -Be 29
        $line = Format-ClaudeLoginExpiry -Probe $probe
        $line | Should -Match '\[LOGIN-DATE\]'
        $line | Should -Not -Match '\[LOGIN-EXPIRY\]'
    }

    It 'an expired login warns with a negative day count' {
        $path = Join-Path $script:tmp 'past.json'
        [IO.File]::WriteAllText($path, (@{ claudeAiOauth = @{ refreshTokenExpiresAt = $script:now.AddDays(-2).AddHours(-1).ToUnixTimeMilliseconds() } } | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
        $probe = Get-ClaudeLoginExpiry -Path $path -Now $script:now
        $probe.daysLeft | Should -BeLessThan 0
        (Format-ClaudeLoginExpiry -Probe $probe) | Should -Match '\[LOGIN-EXPIRY\]'
    }

    It 'a seat without the field says "no login date on this seat", never fine' {
        $path = Join-Path $script:tmp 'nofield.json'
        [IO.File]::WriteAllText($path, '{"claudeAiOauth":{"accessToken":"DECOY-ACCESS"}}', [Text.UTF8Encoding]::new($false))
        $probe = Get-ClaudeLoginExpiry -Path $path -Now $script:now
        $probe.state | Should -Be 'no-date'
        $line = Format-ClaudeLoginExpiry -Probe $probe
        $line | Should -Match 'no login date on this seat'
        $line | Should -Not -Match '(?i)\bfine\b'
        $line | Should -Not -Match 'DECOY'
    }

    It 'an absent file says "no login date on this seat"' {
        $probe = Get-ClaudeLoginExpiry -Path (Join-Path $script:tmp 'not-there.json') -Now $script:now
        $probe.state | Should -Be 'absent'
        (Format-ClaudeLoginExpiry -Probe $probe) | Should -Match 'no login date on this seat'
    }

    It 'an unreadable file is UNKNOWN and leaks no token' {
        $path = Join-Path $script:tmp 'bad.json'
        [IO.File]::WriteAllText($path, '{"claudeAiOauth":{"accessToken":"DECOY-ACCESS"', [Text.UTF8Encoding]::new($false))
        $probe = Get-ClaudeLoginExpiry -Path $path -Now $script:now
        $probe.state | Should -Be 'unreadable'
        $line = Format-ClaudeLoginExpiry -Probe $probe
        $line | Should -Match 'UNKNOWN'
        $line | Should -Not -Match 'DECOY'
        $line | Should -Not -Match '(?i)\bfine\b'
    }

    It 'reads milliseconds, seconds and an ISO string' {
        $path = Join-Path $script:tmp 'iso.json'
        [IO.File]::WriteAllText($path, (@{ claudeAiOauth = @{ refreshTokenExpiresAt = '2027-01-14T08:24:07Z' } } | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
        (Get-ClaudeLoginExpiry -Path $path -Now $script:now).expiresOn.ToString('yyyy-MM-dd') | Should -Be '2027-01-14'
        $path2 = Join-Path $script:tmp 'seconds.json'
        [IO.File]::WriteAllText($path2, (@{ claudeAiOauth = @{ refreshTokenExpiresAt = $script:now.AddDays(10).ToUnixTimeSeconds() } } | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
        (Get-ClaudeLoginExpiry -Path $path2 -Now $script:now).daysLeft | Should -Be 10
    }

    It 'a null probe and an unknown state degrade to UNKNOWN' {
        (Format-ClaudeLoginExpiry -Probe $null) | Should -Match 'UNKNOWN'
        (Format-ClaudeLoginExpiry -Probe @{ state = 'future-shape' }) | Should -Match 'UNKNOWN'
    }

    It 'the trace pattern recognises the message of the two stops, not its citations' {
        $preflight = Get-Content (Join-Path $script:repo 'scripts/claude/executor-preflight.ps1') -Raw
        $m = [regex]::Match($preflight, "\`$script:oauthExpiryBasePattern = '([^']+)'")
        $m.Success | Should -BeTrue
        $pattern = New-OAuthExpiryPattern -BasePattern $m.Groups[1].Value
        $newError = '{"type":"assistant","message":{"content":[{"type":"text","text":"Failed to authenticate: this login reached its time limit and cannot be renewed. Run `claude auth login` to sign in again, or use `claude setup-token` and set CLAUDE_CODE_OAUTH_TOKEN for unattended jobs"}]},"isApiErrorMessage":true}'
        $newError | Should -Match $pattern
        '{"isApiErrorMessage":true,"message":{"content":[{"text":"Failed to authenticate: this login reached its time limit and cannot be renewed"}]}}' | Should -Match $pattern
        '{"message":{"content":[{"text":"Failed to authenticate: OAuth session expired and could not be refreshed"}]},"isApiErrorMessage":true}' | Should -Match $pattern
        '{"type":"user","message":{"content":[{"type":"tool_result","content":"grep this login reached its time limit and cannot be renewed"}]}}' | Should -Not -Match $pattern
        '{"type":"user","message":{"content":[{"type":"tool_result","content":"grep OAuth session expired"}]}}' | Should -Not -Match $pattern
        '{"text":"this login reached its time limit and cannot be renewed"}' | Should -Not -Match $pattern
    }

    It 'the pre-flight wires the probe before the trace scan' {
        $preflight = Get-Content (Join-Path $script:repo 'scripts/claude/executor-preflight.ps1') -Raw
        $preflight | Should -Match '\$loginExpiry = Get-ClaudeLoginExpiry'
        $preflight | Should -Match 'Format-ClaudeLoginExpiry -Probe \$loginExpiry'
        $preflight | Should -Match 'loginExpiryWarned'
        $preflight | Should -Match ([regex]::Escape(". (Join-Path `$PSScriptRoot '..\common\claude-login-expiry.ps1')"))
    }

    It 'the executor entry point names the [LOGIN-EXPIRY] relay, and the command hands over to it' {
        # #5627 : one carrier. The relay is demanded of the skill; the command
        # is demanded to point at it.
        (Get-Content (Join-Path $script:repo '.claude/skills/executor/SKILL.md') -Raw) | Should -Match '\[LOGIN-EXPIRY\]'
        (Get-Content (Join-Path $script:repo '.claude/commands/executor.md') -Raw) | Should -Match 'skills[\\/]executor[\\/]SKILL\.md'
    }
}
