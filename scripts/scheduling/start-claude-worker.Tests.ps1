# Pester tests for start-claude-worker.ps1 — #3905 (claude_code_version_too_old surfacing).
#
# The worker is a 5000-line monolith with network side effects: not drivable from a
# bench. What IS provable without executing it:
#   - the DETECTION regex actually shipped in the file (extracted, not re-typed — a
#     bench that matches its own prose proves nothing) runs against the incident's
#     real emission form and REJECTS the prose false-positive class;
#   - the WIRING: flag flows into the $Result hashtable and the worker report
#     template, and the run log carries the CLI version line (demand 1, already in
#     place via Test-ClaudeCLI).
#
# Run:  pwsh -File scripts/testing/run-pester-tests.ps1 -Path scripts/scheduling/start-claude-worker.Tests.ps1

BeforeAll {
    $target = Join-Path $PSScriptRoot 'start-claude-worker.ps1'
    $script:src = Get-Content -LiteralPath $target -Raw

    # Extract the SHIPPED regex: '$ClaudeCodeVersionTooOld = $JoinedIterationOutput -match '<pat>''
    $m = [regex]::Match($script:src, "\`$ClaudeCodeVersionTooOld = \`$JoinedIterationOutput -match '([^']+)'")
    $script:versionPattern = if ($m.Success) { $m.Groups[1].Value } else { $null }
}

Describe 'start-claude-worker.ps1 — #3905 claude_code_version_too_old detection' {
    It 'the detection regex is present and extractable from the source (denominator)' {
        $script:versionPattern | Should -Not -BeNullOrEmpty
        $script:versionPattern | Should -Match 'claude_code_version_too_old'
        $script:versionPattern | Should -Match 'API Error'
    }

    It 'matches the incident emission (API Error 400 … version_too_old on one line)' {
        $sample = @(
            'Some prior worker output line.'
            'API Error 400 … claude_code_version_too_old ("Claude Code 2.1.17 does not support this model; version 2.1.280 or newer is required")'
            'Following output line.'
        ) -join "`n"
        $sample | Should -Match $script:versionPattern
    }

    It 'matches the emission with an [ERROR] log prefix' {
        $sample = "[ERROR] API Error 400 claude_code_version_too_old (`"2.1.41 does not support this model`")"
        $sample | Should -Match $script:versionPattern
    }

    It 'REJECTS prose quoting the token (issue title / task body — not an emission)' {
        $sample = @(
            '## Issue Description'
            'Echecs opus silencieux sur CLI < 2.1.280 (claude_code_version_too_old) — rendre la cause visible dans le rapport worker'
            'The worker should surface claude_code_version_too_old when it appears.'
        ) -join "`n"
        $sample | Should -Not -Match $script:versionPattern
    }

    It 'REJECTS an API Error emission WITHOUT the version token (stays #2968-generic)' {
        $sample = 'API Error 429: rate limit exceeded, retry after 60s'
        $sample | Should -Not -Match $script:versionPattern
    }
}

Describe 'start-claude-worker.ps1 — #3905 wiring (flag reaches log, result, report)' {
    It 'flag is assigned into the returned $Result hashtable' {
        $script:src | Should -Match 'claudeCodeVersionTooOld = \$ClaudeCodeVersionTooOld'
    }

    It 'worker report template carries a dedicated CLI-too-old line keyed on the flag' {
        $script:src | Should -Match '\$Result\.claudeCodeVersionTooOld'
        $script:src | Should -Match 'CLI trop ancien'
    }

    It 'demand 1: the run log records the CLI version (Test-ClaudeCLI, called from main pre-flight)' {
        $script:src | Should -Match 'Write-Log "Claude CLI: \$Version"'
        $script:src | Should -Match 'if \(-not \(Test-ClaudeCLI\)\)'
    }
}

# --- Re-request review after CHANGES_REQUESTED fixes (dispatch ai-01 2026-10-05) ---
#
# The rule: « une review plus ancienne que le dernier commit est la dette du
# reviewer ». The decision core (Get-StaleReviewers) is pure — extracted from
# the SHIPPED source like claim-lock/Hide-SecretLikeArgs suites, never
# re-typed — and driven here with gh-shaped review JSON. The I/O wrapper
# (Request-StaleReview) and its hook in the #2157 re-push branch are asserted
# on the raw source.

Describe 'start-claude-worker.ps1 — Get-StaleReviewers decision core (behavioral)' {
    BeforeAll {
        # Extract the SHIPPED function (first column-0 closing brace = its own end).
        $m = [regex]::Match($script:src, '(?s)(function Get-StaleReviewers \{.*?\r?\n\})')
        if (-not $m.Success) { throw 'Get-StaleReviewers not found in start-claude-worker.ps1' }
        Invoke-Expression $m.Groups[1].Value
    }

    It 'CHANGES_REQUESTED older than head commit → reviewer re-requested (the debt case)' {
        $json = '[{"state":"CHANGES_REQUESTED","submitted_at":"2026-10-05T10:00:00Z","user":{"login":"reviewer-a"}}]'
        $r = Get-StaleReviewers -ReviewsJson $json -HeadCommitDate '2026-10-05T12:00:00Z' -SelfLogin 'worker'
        @($r) | Should -Be @('reviewer-a')
    }

    It 'APPROVED newer than head commit → excluded (verdict describes the head, no debt)' {
        $json = '[{"state":"APPROVED","submitted_at":"2026-10-05T13:00:00Z","user":{"login":"reviewer-a"}}]'
        $r = Get-StaleReviewers -ReviewsJson $json -HeadCommitDate '2026-10-05T12:00:00Z' -SelfLogin 'worker'
        @($r) | Should -Be @()
    }

    It 'APPROVED older than head commit → included (stale verdict re-opens the debt on ANY state)' {
        $json = '[{"state":"APPROVED","submitted_at":"2026-10-05T10:00:00Z","user":{"login":"reviewer-a"}}]'
        $r = Get-StaleReviewers -ReviewsJson $json -HeadCommitDate '2026-10-05T12:00:00Z' -SelfLogin 'worker'
        @($r) | Should -Be @('reviewer-a')
    }

    It 'latest verdict wins per login — fresh APPROVED supersedes an older CHANGES_REQUESTED from the same reviewer' {
        $json = '[{"state":"CHANGES_REQUESTED","submitted_at":"2026-10-05T08:00:00Z","user":{"login":"reviewer-a"}},{"state":"APPROVED","submitted_at":"2026-10-05T13:00:00Z","user":{"login":"reviewer-a"}}]'
        $r = Get-StaleReviewers -ReviewsJson $json -HeadCommitDate '2026-10-05T12:00:00Z' -SelfLogin 'worker'
        @($r) | Should -Be @()
    }

    It 'excludes the self login (re-requesting the login that pushed is a no-op)' {
        $json = '[{"state":"CHANGES_REQUESTED","submitted_at":"2026-10-05T10:00:00Z","user":{"login":"worker"}}]'
        $r = Get-StaleReviewers -ReviewsJson $json -HeadCommitDate '2026-10-05T12:00:00Z' -SelfLogin 'worker'
        @($r) | Should -Be @()
    }

    It 'COMMENTED-only login excluded (a comment carries no verdict)' {
        $json = '[{"state":"COMMENTED","submitted_at":"2026-10-05T10:00:00Z","user":{"login":"reviewer-a"}}]'
        $r = Get-StaleReviewers -ReviewsJson $json -HeadCommitDate '2026-10-05T12:00:00Z' -SelfLogin 'worker'
        @($r) | Should -Be @()
    }

    It 'mixed fleet: only stale, non-self, verdict-carrying logins returned' {
        $json = @(
            '[{"state":"CHANGES_REQUESTED","submitted_at":"2026-10-05T10:00:00Z","user":{"login":"stale-one"}}'
            ',{"state":"APPROVED","submitted_at":"2026-10-05T13:00:00Z","user":{"login":"fresh-one"}}'
            ',{"state":"CHANGES_REQUESTED","submitted_at":"2026-10-05T09:00:00Z","user":{"login":"worker"}}'
            ',{"state":"COMMENTED","submitted_at":"2026-10-05T09:30:00Z","user":{"login":"commenter"}}'
            ',{"state":"CHANGES_REQUESTED","submitted_at":"2026-10-05T09:00:00Z","user":{"login":"stale-two"}}]'
        ) -join ''
        $r = @(Get-StaleReviewers -ReviewsJson $json -HeadCommitDate '2026-10-05T12:00:00Z' -SelfLogin 'worker')
        $r.Count | Should -Be 2
        $r | Should -Contain 'stale-one'
        $r | Should -Contain 'stale-two'
    }

    It 'unparseable head date → fail-open @() (a bad date never triggers a re-request)' {
        $json = '[{"state":"CHANGES_REQUESTED","submitted_at":"2026-10-05T10:00:00Z","user":{"login":"reviewer-a"}}]'
        $r = Get-StaleReviewers -ReviewsJson $json -HeadCommitDate 'not-a-date' -SelfLogin 'worker'
        @($r) | Should -Be @()
    }

    It 'unparseable review date → that review skipped, other reviewers still served' {
        $json = '[{"state":"CHANGES_REQUESTED","submitted_at":"garbage","user":{"login":"broken-date"}},{"state":"CHANGES_REQUESTED","submitted_at":"2026-10-05T10:00:00Z","user":{"login":"reviewer-a"}}]'
        $r = @(Get-StaleReviewers -ReviewsJson $json -HeadCommitDate '2026-10-05T12:00:00Z' -SelfLogin 'worker')
        $r | Should -Be @('reviewer-a')
    }

    It 'empty reviews json → @()' {
        $r = Get-StaleReviewers -ReviewsJson '' -HeadCommitDate '2026-10-05T12:00:00Z' -SelfLogin 'worker'
        @($r) | Should -Be @()
    }

    It 'malformed json → @() (catch = fail-open, never throws)' {
        $r = Get-StaleReviewers -ReviewsJson 'not-json-at-all' -HeadCommitDate '2026-10-05T12:00:00Z' -SelfLogin 'worker'
        @($r) | Should -Be @()
    }
}

Describe 'start-claude-worker.ps1 — Request-StaleReview wiring (re-push branch)' {
    It 'both functions are defined before New-WorkerPR' {
        $script:src | Should -Match '(?s)function Get-StaleReviewers \{.*?function Request-StaleReview \{.*?function New-WorkerPR \{'
    }

    It 'hook: the #2157 existing-PR branch calls Request-StaleReview before returning the PR url' {
        $script:src | Should -Match '(?s)PR already exists for branch.*?Request-StaleReview -PrUrl "\$ExistingPR"\.Trim\(\).*?return "\$ExistingPR"\.Trim\(\)'
    }

    It 're-request goes through the requested_reviewers endpoint (POST)' {
        $script:src | Should -Match 'requested_reviewers'
        $script:src | Should -Match '-X POST'
    }

    It 'never stacks a second nudge: skips when reviewRequests already pending' {
        $script:src | Should -Match 'reviewRequests'
        $script:src | Should -Match 'Re-review skip'
    }

    It 'never fatal: wrapper failure logs WARN, not throw' {
        $script:src | Should -Match '(?s)function Request-StaleReview \{.*?Write-Log "Request-StaleReview non-fatal failure.*?"WARN"'
    }

    It 'policy doc carries the rule: une review plus ancienne que le dernier commit est la dette du reviewer' {
        $policy = Join-Path $PSScriptRoot '..\..\docs\harness\coordinator-specific\pr-review-policy.md'
        (Get-Content -LiteralPath $policy -Raw) | Should -Match 'dette du reviewer'
    }
}

# --- Test-SkAgentAvailable: the handshake must reach a healthy server intact ---
#
# Measured ai-01 2026-11-01: 14 worker runs with "sk-agent pre-flight FAILED" since
# 02/10, 0 OK, while sk-agent answered in 12 s from pwsh 7. Under powershell.exe 5.1
# on a UTF-8 system code page (ACP 65001), `$Request | & cmd ...` writes EF BB BF
# before the request; the MCP parser rejects '﻿{...' as invalid JSON. The
# SHIPPED function is extracted and run in a powershell.exe 5.1 child (the engine
# the worker runs under) against a stub server that answers only a request whose
# first stdin byte is '{'. The BOM reproduces on a 65001 seat; a 1252 runner
# cannot produce it, so there the first case is a non-regression of the redirect.

Describe 'start-claude-worker.ps1 — Test-SkAgentAvailable handshake (behavioral, PS 5.1 child)' {
    BeforeAll {
        $script:ps51 = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $script:canRun = $env:WINDIR -and (Test-Path -LiteralPath $script:ps51)
        $m = [regex]::Match($script:src, '(?s)(function Test-SkAgentAvailable \{.*?\r?\n\})')
        if (-not $m.Success) { throw 'Test-SkAgentAvailable not found in start-claude-worker.ps1' }
        $script:fnText = $m.Groups[1].Value

        function script:Invoke-Preflight([string]$StubBody) {
            $root = Join-Path $TestDrive ([guid]::NewGuid().ToString('N'))
            $skDir = Join-Path $root 'mcps\internal\servers\sk-agent'
            New-Item -ItemType Directory -Path $skDir -Force | Out-Null
            Set-Content -LiteralPath (Join-Path $skDir 'sk_agent_config.json') -Value '{}' -Encoding ASCII
            Set-Content -LiteralPath (Join-Path $skDir 'run-sk-agent.ps1') -Value $StubBody -Encoding ASCII
            $log = Join-Path $root 'worker.log'
            $harness = @"
`$RepoRoot = '$root'
function Write-Log { param(`$Message, `$Level = 'INFO') Add-Content -LiteralPath '$log' -Value "[`$Level] `$Message" }
$($script:fnText)
`$r = Test-SkAgentAvailable -TimeoutSeconds 60
"RESULT=`$r"
"@
            $hp = Join-Path $root 'harness.ps1'
            # BOM: powershell.exe 5.1 reads a BOM-less script as ANSI, and the
            # extracted function carries non-ASCII comments.
            [System.IO.File]::WriteAllText($hp, $harness, (New-Object System.Text.UTF8Encoding $true))
            $out = & $script:ps51 -NoProfile -ExecutionPolicy Bypass -File $hp 2>&1
            [pscustomobject]@{
                Result = (@($out) -match '^RESULT=' | Select-Object -Last 1)
                Log    = if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Raw } else { '' }
            }
        }

        # Answers JSON-RPC only when the first stdin byte is '{' (0x7B); otherwise
        # reports the first bytes it got, like the real parser error does.
        $script:healthyStub = @'
$s = [Console]::OpenStandardInput(); $buf = New-Object byte[] 4096; $n = $s.Read($buf, 0, 4096)
if ($n -gt 0 -and $buf[0] -eq 0x7B) { [Console]::Out.WriteLine('{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2024-11-05"}}') }
else { [Console]::Out.WriteLine('stub: Invalid JSON, stdin starts with ' + (($buf[0..([Math]::Max(0, [Math]::Min($n, 3) - 1))] | ForEach-Object { '{0:x2}' -f $_ }) -join '')) }
'@
        $script:brokenStub = @'
[Console]::Out.WriteLine('stub-marker-4471: validation error for JSONRPCMessage')
'@
    }

    It 'a healthy server answers: the request reaches its stdin starting with "{" and the verdict is OK' {
        if (-not $script:canRun) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $r = Invoke-Preflight $script:healthyStub
        $r.Result | Should -Be 'RESULT=True'
        $r.Log | Should -Match 'sk-agent pre-flight OK'
    }

    It 'a server that never answers "result" fails, and the FAILED line names what was received' {
        if (-not $script:canRun) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $r = Invoke-Preflight $script:brokenStub
        $r.Result | Should -Be 'RESULT=False'
        $r.Log | Should -Match 'pre-flight FAILED.*stub-marker-4471'
    }
}

# --- #4651: Get-IssueProjectFields must run graphql under an identity WITH read:project ---
#
# Measured ai-01 11/11: the machine's ACTIVE gh account (jsboige) lacks read:project,
# so every project-fields read died on INSUFFICIENT_SCOPES and the worker picked
# NOTHING for 26 passes while reporting exit 0 « propre ». The SHIPPED functions are
# extracted and driven in a powershell.exe 5.1 child (the worker's engine) against a
# gh.cmd shim placed FIRST on PATH:
#   - `gh auth status` lists an ACTIVE account WITHOUT the scope + others;
#   - `gh api graphql` fails INSUFFICIENT_SCOPES unless GH_TOKEN carries the scoped
#     account's token — so a green eligibility result PROVES the token was pinned;
#   - `gh auth token --user X` serves the scoped token (or fails, per scenario).
# On the pre-fix code (92688ada) the same harness gets INSUFFICIENT_SCOPES → NULL.

Describe 'start-claude-worker.ps1 — #4651 project-fields identity (behavioral, PS 5.1 child + gh shim)' {
    BeforeAll {
        $script:ps51 = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $script:canRun = $env:WINDIR -and (Test-Path -LiteralPath $script:ps51)
        $script:token = 'shim-ghp-project-reader-4651'
        $script:envToken = 'shim-ghp-env-reader-4651'

        # Extract by NEXT top-level 'function' boundary — Get-IssueProjectFields holds
        # a column-0 '}' inside its GraphQL here-string, so a lazy 'first \n\}' regex
        # would truncate it.
        function script:Get-FunctionChunk([string]$Name, [string]$Source) {
            $start = $Source.IndexOf("function $Name ")
            if ($start -lt 0) { return $null }
            $end = $Source.IndexOf("`nfunction ", $start + 10)
            if ($end -lt 0) { return $null }
            return $Source.Substring($start, $end - $start + 1)
        }
        $script:fnFields = Get-FunctionChunk 'Get-IssueProjectFields' $script:src
        if (-not $script:fnFields) { throw 'Get-IssueProjectFields not found in start-claude-worker.ps1' }
        # $null on the pre-fix base (92688ada) — the harness then runs the legacy
        # function as-is and MUST go red behaviorally (INSUFFICIENT_SCOPES → NULL).
        $script:fnResolver = Get-FunctionChunk 'Resolve-ProjectGhReader' $script:src
        if ($null -eq $script:fnResolver) { $script:fnResolver = '' }

        $script:fieldsJson = '{"data":{"repository":{"issue":{"projectItems":{"nodes":[{"fieldValues":{"nodes":[{"name":"myia-po-2024","field":{"name":"Machine"}},{"name":"worker","field":{"name":"Execution"}}]}}]}}}}}'

        # Active account has NO scope; project-reader HAS it and serves a token.
        # graphql only answers the token-bearing caller — everything else
        # INSUFFICIENT_SCOPES, like the real API answers a scope-less token.
        $script:shimEligible = @"
@echo off
if "%1"=="auth" goto auth
goto api

:auth
if not "%2"=="status" goto token
echo github.com
echo   Logged in to github.com account active-no-scope ^(keyring^)
echo   - Active account: true
echo   - Token scopes: 'gist', 'read:org', 'repo', 'workflow'
echo github.com
echo   Logged in to github.com account project-reader ^(keyring^)
echo   - Active account: false
echo   - Token scopes: 'gist', 'read:org', 'read:project', 'repo', 'workflow'
exit /b 0

:token
if not "%4"=="project-reader" goto tokenfail
echo $script:token
exit /b 0
:tokenfail
echo no token for user %4
exit /b 1

:api
if not defined GH_TOKEN goto scopesfail
if "%GH_TOKEN%"=="$script:token" goto gql
goto scopesfail

:gql
echo $script:fieldsJson
exit /b 0

:scopesfail
echo {"errors":[{"type":"INSUFFICIENT_SCOPES","message":"shim 4651: read:project required, got GH_TOKEN state mismatch"}]}
exit /b 1
"@

        # No account carries read:project anywhere.
        $script:shimNoScope = @"
@echo off
if "%1"=="auth" goto auth
goto api

:auth
if not "%2"=="status" goto token
echo github.com
echo   Logged in to github.com account active-no-scope ^(keyring^)
echo   - Active account: true
echo   - Token scopes: 'gist', 'read:org', 'repo', 'workflow'
echo github.com
echo   Logged in to github.com account second-no-scope ^(keyring^)
echo   - Active account: false
echo   - Token scopes: 'gist', 'read:org', 'repo'
exit /b 0

:token
echo no token for user %4
exit /b 1

:api
echo {"errors":[{"type":"INSUFFICIENT_SCOPES","message":"shim 4651: read:project required"}]}
exit /b 1
"@

        # Scan would find scan-scoped (token fetch FAILS); the env override names
        # env-project-reader, whose token works. Proves the override outranks the scan.
        $script:shimEnvOverride = @"
@echo off
if "%1"=="auth" goto auth
goto api

:auth
if not "%2"=="status" goto token
echo github.com
echo   Logged in to github.com account active-no-scope ^(keyring^)
echo   - Active account: true
echo   - Token scopes: 'gist', 'read:org', 'repo', 'workflow'
echo github.com
echo   Logged in to github.com account scan-scoped ^(keyring^)
echo   - Active account: false
echo   - Token scopes: 'gist', 'read:org', 'read:project', 'repo'
exit /b 0

:token
if not "%4"=="env-project-reader" goto tokenfail
echo $script:envToken
exit /b 0
:tokenfail
echo no token for user %4
exit /b 1

:api
if not defined GH_TOKEN goto scopesfail
if "%GH_TOKEN%"=="$script:envToken" goto gql
goto scopesfail

:gql
echo {"data":{"repository":{"issue":{"projectItems":{"nodes":[{"fieldValues":{"nodes":[{"name":"via-env-override","field":{"name":"Machine"}}]}}]}}}}}
exit /b 0

:scopesfail
echo {"errors":[{"type":"INSUFFICIENT_SCOPES","message":"shim 4651: read:project required"}]}
exit /b 1
"@

        # po-204 measured case 11/11: the ACTIVE account carries the WRITE scope
        # 'project' (implies read) — zero INSUFFICIENT_SCOPES emissions there.
        # A scan matching only 'read:project' would find nobody and REGRESS this
        # seat from working to fail-closed.
        $script:shimWriteScope = @"
@echo off
if "%1"=="auth" goto auth
goto api

:auth
if not "%2"=="status" goto token
echo github.com
echo   Logged in to github.com account active-write-scope ^(keyring^)
echo   - Active account: true
echo   - Token scopes: 'gist', 'project', 'read:org', 'repo', 'workflow'
exit /b 0

:token
if not "%4"=="active-write-scope" goto tokenfail
echo shim-ghp-active-project-4651
exit /b 0
:tokenfail
echo no token for user %4
exit /b 1

:api
if not defined GH_TOKEN goto scopesfail
if "%GH_TOKEN%"=="shim-ghp-active-project-4651" goto gql
goto scopesfail

:gql
echo {"data":{"repository":{"issue":{"projectItems":{"nodes":[{"fieldValues":{"nodes":[{"name":"via-active-project-scope","field":{"name":"Machine"}}]}}]}}}}}
exit /b 0

:scopesfail
echo {"errors":[{"type":"INSUFFICIENT_SCOPES","message":"shim 4651: read:project required"}]}
exit /b 1
"@

        # Runs the shipped functions in a PS 5.1 child with the shim first on PATH.
        function script:Invoke-ProjectFieldsRead {
            param([string]$GhCmdText, [int[]]$Issues = @(4651), [hashtable]$EnvSet = @{})

            $root = Join-Path $TestDrive ([guid]::NewGuid().ToString('N'))
            $bin = Join-Path $root 'bin'
            New-Item -ItemType Directory -Path $bin -Force | Out-Null
            [System.IO.File]::WriteAllText((Join-Path $bin 'gh.cmd'), $GhCmdText, (New-Object System.Text.ASCIIEncoding))
            $log = Join-Path $root 'worker.log'

            $envLines = ($EnvSet.GetEnumerator() | ForEach-Object { '$env:{0} = ''{1}''' -f $_.Key, $_.Value }) -join "`r`n"
            $harness = @'
[Environment]::SetEnvironmentVariable('GH_TOKEN', $null, 'Process')
$env:PATH = '{BIN};' + $env:PATH
{ENV}
function Write-Log { param([string]$Message, [string]$Level = 'INFO') Add-Content -LiteralPath '{LOG}' -Value "[$Level] $Message" -Encoding UTF8 }
{RESOLVER}
{FIELDS}
foreach ($n in @({ISSUES})) {
    $f = Get-IssueProjectFields -IssueNumber $n
    if ($null -eq $f) { "FIELDS|$n|NULL" } else { "FIELDS|$n|" + (($f.GetEnumerator() | Sort-Object Key | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ',') }
}
if ($null -ne [Environment]::GetEnvironmentVariable('GH_TOKEN','Process')) { 'GH_TOKEN_AFTER=defined' } else { 'GH_TOKEN_AFTER=undefined' }
'@
            $harness = $harness.Replace('{BIN}', $bin).Replace('{LOG}', $log).Replace('{ENV}', $envLines).Replace('{RESOLVER}', $script:fnResolver).Replace('{FIELDS}', $script:fnFields).Replace('{ISSUES}', ($Issues -join ','))
            $hp = Join-Path $root 'harness.ps1'
            # BOM: powershell.exe 5.1 reads a BOM-less script as ANSI, and the
            # shipped functions carry non-ASCII comments.
            [System.IO.File]::WriteAllText($hp, $harness, (New-Object System.Text.UTF8Encoding $true))
            $out = & $script:ps51 -NoProfile -ExecutionPolicy Bypass -File $hp 2>&1
            [pscustomobject]@{
                Out = ($out -join "`n")
                Log = if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Raw } else { '' }
            }
        }
    }

    It 'AC1: active account lacks read:project, another carries it → fields read, issue ELIGIBLE (red on 92688ada)' {
        if (-not $script:canRun) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $r = Invoke-ProjectFieldsRead -GhCmdText $script:shimEligible -Issues @(4651)
        $r.Out | Should -Match 'FIELDS\|4651\|.*Machine=myia-po-2024'
        $r.Out | Should -Not -Match 'FIELDS\|4651\|NULL'
        $r.Log | Should -Match 'Identité Project \(read:project\) : project-reader'
        $r.Log | Should -Not -Match 'INSUFFICIENT_SCOPES'
    }

    It 'AC1 (pinning is per-call): GH_TOKEN is undefined again once the graphql call returns' {
        if (-not $script:canRun) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $r = Invoke-ProjectFieldsRead -GhCmdText $script:shimEligible -Issues @(4651)
        $r.Out | Should -Match 'FIELDS\|4651\|.*Machine=myia-po-2024'
        $r.Out | Should -Match 'GH_TOKEN_AFTER=undefined'
    }

    It 'resolution happens ONCE per pass: two issues read, a single identity INFO line' {
        if (-not $script:canRun) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $r = Invoke-ProjectFieldsRead -GhCmdText $script:shimEligible -Issues @(4651, 4652)
        $r.Out | Should -Match 'FIELDS\|4651\|.*Machine=myia-po-2024'
        $r.Out | Should -Match 'FIELDS\|4652\|.*Machine=myia-po-2024'
        @([regex]::Matches($r.Log, 'Identité Project')).Count | Should -Be 1
    }

    It 'AC2: NO account with read:project → exactly ONE ERROR line per pass, issues stay skipped (fail-closed)' {
        if (-not $script:canRun) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $r = Invoke-ProjectFieldsRead -GhCmdText $script:shimNoScope -Issues @(4651, 4652)
        $r.Out | Should -Match 'FIELDS\|4651\|NULL'
        $r.Out | Should -Match 'FIELDS\|4652\|NULL'
        @([regex]::Matches($r.Log, '\[ERROR\]')).Count | Should -Be 1
        $r.Log | Should -Match 'aucun compte gh avec read:project : le worker ne peut piocher aucune issue'
        # The ERROR line REPLACES the per-issue WARN repetition, it does not stack on it
        $r.Log | Should -Not -Match 'INSUFFICIENT_SCOPES'
    }

    It 'AC3: the pinned token never appears in any log line nor on stdout' {
        if (-not $script:canRun) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $r = Invoke-ProjectFieldsRead -GhCmdText $script:shimEligible -Issues @(4651)
        $r.Log | Should -Not -Match [regex]::Escape($script:token)
        $r.Out | Should -Not -Match [regex]::Escape($script:token)
    }

    It 'CLAUDE_WORKER_PROJECT_GH_USER outranks the gh auth status scan' {
        if (-not $script:canRun) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $r = Invoke-ProjectFieldsRead -GhCmdText $script:shimEnvOverride -Issues @(4651) -EnvSet @{ CLAUDE_WORKER_PROJECT_GH_USER = 'env-project-reader' }
        $r.Out | Should -Match 'FIELDS\|4651\|.*Machine=via-env-override'
        $r.Log | Should -Match 'Identité Project \(read:project\) : env-project-reader'
        $r.Log | Should -Not -Match 'scan-scoped'
        $r.Log | Should -Not -Match [regex]::Escape($script:envToken)
    }

    It "scope 'project' (write, implies read) qualifies — po-204 measured case, 0 emission there" {
        if (-not $script:canRun) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $r = Invoke-ProjectFieldsRead -GhCmdText $script:shimWriteScope -Issues @(4651)
        $r.Out | Should -Match 'FIELDS\|4651\|.*Machine=via-active-project-scope'
        $r.Log | Should -Match 'Identité Project \(read:project\) : active-write-scope'
        $r.Log | Should -Not -Match 'INSUFFICIENT_SCOPES'
    }
}

# --- #4900: the shipped env-injection section must run under powershell.exe 5.1 ---
# -AsHashtable is PS 7-only. SilentlyContinue does not make it return $null under 5.1:
# it raises a parameter-binding error, the catch logs a WARN, and #4815 has no .env
# fallback. Extract the SHIPPED section (not a reimplementation) and execute it against
# a synthetic USERPROFILE. Values are compared, never printed: no real config or .env
# is read, and neither the log nor stdout may carry a fixture value.
Describe 'start-claude-worker.ps1 — #4900 env injection (behavioral, PS 5.1 child)' {
    BeforeAll {
        $script:ps51 = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $script:canRun4900 = $env:WINDIR -and (Test-Path -LiteralPath $script:ps51)
        $m = [regex]::Match($script:src, '(?s)(# #2252:.*?)(?=# #2280:)')
        if (-not $m.Success) { throw 'The #2252/#4815 injection section was not found' }
        $script:injection4900 = $m.Groups[1].Value

        # Extracted from the WORKER, not from the dispatcher it was copied from: a broken
        # or missing worker helper must fail here, not be masked by a healthy sibling.
        $m = [regex]::Match($script:src, '(?s)(function ConvertFrom-JsonToDictionary \{.*?\r?\n\})')
        if (-not $m.Success) { throw 'ConvertFrom-JsonToDictionary not found in start-claude-worker.ps1' }
        $script:helper4900 = $m.Groups[1].Value

        $script:fixtureValues4900 = @(
            'fixture-only-rsm-value-4900',
            'fixture-only-searxng-value-4900',
            'fixture-only-hub-value-4900'
        )

        $script:writeLog4900 = [regex]::Match($script:src, '(?s)(function Write-Log \{.*?\r?\n\})').Groups[1].Value
        if (-not $script:writeLog4900) { throw 'Write-Log not found' }

        function script:Invoke-EnvInjection4900([string]$Engine) {
            $root = Join-Path $TestDrive ([guid]::NewGuid().ToString('N'))
            $homeDir = Join-Path $root 'home'
            New-Item -ItemType Directory -Path $homeDir -Force | Out-Null
            $log = Join-Path $root 'worker.log'
            $config = @'
{
  "projects": { "d:/case-collision": {}, "D:/case-collision": {} },
  "mcpServers": {
    "roo-state-manager": { "env": {
      "WORKER_4900_RSM_FIXTURE": "fixture-only-rsm-value-4900",
      "WORKER_4900_PRESET_FIXTURE": "must-not-be-overwritten"
    } },
    "sk-agent": { "env": {
      "SEARXNG_URL": "fixture-only-searxng-value-4900",
      "HUB_BASE_URL": "fixture-only-hub-value-4900",
      "WORKER_4900_NOT_ALLOWED": "must-not-be-injected"
    } }
  }
}
'@
            [System.IO.File]::WriteAllText((Join-Path $homeDir '.claude.json'), $config, (New-Object System.Text.UTF8Encoding $false))
            $harness = @'
$ErrorActionPreference = 'Continue'
$env:USERPROFILE = '{HOME}'
$env:WORKER_4900_PRESET_FIXTURE = 'original-process-value'
foreach ($name in @('WORKER_4900_RSM_FIXTURE', 'SEARXNG_URL', 'HUB_BASE_URL', 'WORKER_4900_NOT_ALLOWED')) {
    [Environment]::SetEnvironmentVariable($name, $null, 'Process')
}
$LogFile = '{LOG}'
{WRITELOG}
{HELPER}
{INJECTION}
foreach ($name in @('WORKER_4900_RSM_FIXTURE', 'SEARXNG_URL', 'HUB_BASE_URL', 'WORKER_4900_NOT_ALLOWED', 'WORKER_4900_PRESET_FIXTURE')) {
    $expected = switch ($name) {
        'WORKER_4900_RSM_FIXTURE' { 'fixture-only-rsm-value-4900' }
        'SEARXNG_URL' { 'fixture-only-searxng-value-4900' }
        'HUB_BASE_URL' { 'fixture-only-hub-value-4900' }
        'WORKER_4900_NOT_ALLOWED' { $null }
        'WORKER_4900_PRESET_FIXTURE' { 'original-process-value' }
    }
    $actual = [Environment]::GetEnvironmentVariable($name, 'Process')
    if ($null -eq $expected) { $ok = [string]::IsNullOrEmpty($actual) }
    else { $ok = $actual -ceq $expected }
    if ($ok) { "ASSERT|$name|OK" } else { "ASSERT|$name|WRONG" }
}
'@
            $harness = $harness.Replace('{HOME}', $homeDir).Replace('{LOG}', $log).
                Replace('{WRITELOG}', $script:writeLog4900).
                Replace('{HELPER}', $script:helper4900).Replace('{INJECTION}', $script:injection4900)
            $hp = Join-Path $root 'harness.ps1'
            # BOM is required: powershell.exe 5.1 otherwise decodes the shipped
            # non-ASCII comments as ANSI.
            [System.IO.File]::WriteAllText($hp, $harness, (New-Object System.Text.UTF8Encoding $true))
            $out = & $Engine -NoProfile -ExecutionPolicy Bypass -File $hp 2>&1
            [pscustomobject]@{
                Out = ($out -join "`n")
                # Under 5.1 the shipped Add-Content writes ANSI, under 7 UTF-8: the accent
                # is engine-dependent and not under test, so assertions match ASCII parts.
                Log = if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Raw } else { '' }
            }
        }
    }

    It 'PS 5.1 injects both allow-listed sk-agent vars and the RSM env, preserving existing values and the allow-list' {
        if (-not $script:canRun4900) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $r = Invoke-EnvInjection4900 $script:ps51
        $r.Out | Should -Not -Match 'WRONG'
        foreach ($name in @('WORKER_4900_RSM_FIXTURE', 'SEARXNG_URL', 'HUB_BASE_URL', 'WORKER_4900_NOT_ALLOWED', 'WORKER_4900_PRESET_FIXTURE')) {
            $r.Out | Should -Match "ASSERT\|$name\|OK"
        }
        $r.Log | Should -Match 'Env inject. \(sk-agent\): SEARXNG_URL'
        $r.Log | Should -Match 'Env inject. \(sk-agent\): HUB_BASE_URL'
        $r.Log | Should -Match 'Env inject.: WORKER_4900_RSM_FIXTURE'
        $r.Log | Should -Not -Match 'AsHashtable|Injection env.*échouée'
    }

    It 'no fixture value reaches the log or stdout' {
        if (-not $script:canRun4900) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $r = Invoke-EnvInjection4900 $script:ps51
        foreach ($value in $script:fixtureValues4900) {
            $r.Log | Should -Not -Match ([regex]::Escape($value))
            $r.Out | Should -Not -Match ([regex]::Escape($value))
        }
    }

    It 'the same shipped section remains green under the current PowerShell 7+ engine' {
        if ($PSVersionTable.PSVersion.Major -lt 7) { Set-ItResult -Skipped -Because 'PowerShell 7+ absent'; return }
        $r = Invoke-EnvInjection4900 (Get-Process -Id $PID).Path
        $r.Out | Should -Not -Match 'WRONG'
        $r.Out | Should -Match 'ASSERT\|SEARXNG_URL\|OK'
        $r.Log | Should -Not -Match 'AsHashtable|Injection env.*échouée'
    }
}

# #5206 — the gh guard: the scheduled Worker approves nothing under another identity, and
# never merges. Incident ms#2119 (08/12): the Worker of ai-01 approved its own PR under
# jsboige, then merged it under myia-ai-01. Same discipline as #4900 above: the SHIPPED
# functions are extracted from the worker (never re-typed) and run in a PS 5.1 child against
# a stub gh; the end-to-end cases call the SHIPPED shims with the SHIPPED decision script, so
# a test that "passes" on its own reimplementation cannot happen.
Describe 'start-claude-worker.ps1 — #5206 gh guard' {
    BeforeAll {
        $script:guardDir5206 = Join-Path $PSScriptRoot 'gh-worker-guard'
        $script:ps515206 = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $script:canRun5206 = [bool]($env:WINDIR -and (Test-Path -LiteralPath $script:ps515206))
        # Git's bash for the shims' bash leg, found by the launcher's own finder, in a PS 5.1
        # child -- never by a look-alike loop here: the first bash.exe on PATH was the WSL
        # launcher on po-2026 (2026-12-09), where the shims are not installed. Empty when the
        # seat has none.
        $script:gitBash5206 = ''
        foreach ($name in @('Test-GitBashVersion', 'Test-GitBashBuild', 'Find-GitBash')) {
            $found = [regex]::Match($script:src, "(?s)(function $name \{.*?\r?\n\})").Groups[1].Value
            if (-not $found) { throw "$name not found in start-claude-worker.ps1" }
            $script:gitBash5206 += $found + "`n"
        }

        # The PS 5.1 child is read through .NET, never through `& powershell.exe ... 2>&1`:
        # under Windows PowerShell 5.1 that redirection turns each line the child writes to
        # stderr into an error record, and with $ErrorActionPreference = 'Stop' in the
        # caller's scope the first one terminates the test, with the refusal's own text as
        # the message (measured 2026-12-09 under 5.1.17763.9479 and Pester 6.2.0: the two
        # tests whose child refuses came back red with Stop in the caller's global or script
        # scope, and nothing did without it). Returns what the child wrote, stdout then stderr.
        function script:Invoke-Child5206([string]$Arguments) {
            $encoding = [Text.Encoding]::Default
            try { $encoding = [Console]::OutputEncoding } catch { }
            $startInfo = New-Object System.Diagnostics.ProcessStartInfo
            $startInfo.FileName = $script:ps515206
            $startInfo.Arguments = $Arguments
            $startInfo.UseShellExecute = $false
            $startInfo.RedirectStandardOutput = $true
            $startInfo.RedirectStandardError = $true
            $startInfo.StandardOutputEncoding = $encoding
            $startInfo.StandardErrorEncoding = $encoding
            $startInfo.CreateNoWindow = $true
            if ($null -ne $script:modulePath5206) { $startInfo.EnvironmentVariables['PSModulePath'] = $script:modulePath5206 }
            $startInfo.WorkingDirectory = $PWD.ProviderPath
            $proc = [System.Diagnostics.Process]::Start($startInfo)
            $errTask = $proc.StandardError.ReadToEndAsync()
            $outTask = $proc.StandardOutput.ReadToEndAsync()
            $proc.WaitForExit()
            return ($outTask.Result + $errTask.Result)
        }

        # The module path PowerShell hands to a child it launches itself, measured once: under
        # PowerShell 7 it is the variable without the three directories of that version, and a
        # 5.1 child that inherits them finds a Microsoft.PowerShell.Security it cannot load
        # (measured 2026-12-09 under 7.6.10: 3 tests red, starting with Get-ExecutionPolicy).
        # A .NET start inherits the variable as it stands, so it is handed this value instead.
        $script:modulePath5206 = $null
        if ($script:canRun5206) {
            $script:modulePath5206 = (@(& $script:ps515206 -NoProfile -Command '$env:PSModulePath') -join "`n").Trim()
        }

        $script:bash5206 = ''
        $script:bashFinder5206 = 'powershell.exe 5.1 absent'
        if ($script:canRun5206) {
            $finder = Join-Path $TestDrive 'find-git-bash.ps1'
            $finderText = $script:gitBash5206 + '$bash = Find-GitBash' + "`n" +
                'if ($bash) { "MARK|bash|$bash" } else { ''MARK|bash|absent'' }' + "`n"
            [IO.File]::WriteAllText($finder, $finderText, (New-Object System.Text.UTF8Encoding $true))
            $script:bashFinder5206 = (Invoke-Child5206 "-NoProfile -ExecutionPolicy Bypass -File `"$finder`"").Trim()
            $mark = @($script:bashFinder5206 -split "`r?`n") | Where-Object { $_ -like 'MARK|bash|*' } | Select-Object -First 1
            if ($mark -and $mark -ne 'MARK|bash|absent') { $script:bash5206 = $mark.Substring('MARK|bash|'.Length) }
        }

        $m = [regex]::Match($script:src, '(?s)(function Enable-GhWorkerGuard \{.*?\r?\n\})')
        if (-not $m.Success) { throw 'Enable-GhWorkerGuard not found in start-claude-worker.ps1' }
        $script:enable5206 = $m.Groups[1].Value
        $m = [regex]::Match($script:src, '(?s)(function Disable-GhWorkerGuard \{.*?\r?\n\})')
        if (-not $m.Success) { throw 'Disable-GhWorkerGuard not found in start-claude-worker.ps1' }
        $script:disable5206 = $m.Groups[1].Value
        $script:writeLog5206 = [regex]::Match($script:src, '(?s)(function Write-Log \{.*?\r?\n\})').Groups[1].Value
        if (-not $script:writeLog5206) { throw 'Write-Log not found' }
        # Enable calls this one: without it in scope the harness dies on arming.
        $script:selftest5206 = [regex]::Match($script:src, '(?s)(function Test-GhWorkerGuardArmed \{.*?\r?\n\})').Groups[1].Value
        if (-not $script:selftest5206) { throw 'Test-GhWorkerGuardArmed not found in start-claude-worker.ps1' }

        # Runs a body in a PS 5.1 child with the shipped Enable/Disable/self-test in scope.
        # The stubs are .cmd files, so nothing here depends on a real gh being installed.
        function script:Invoke-Guard5206([string]$Body) {
            $root = Join-Path $TestDrive ([guid]::NewGuid().ToString('N'))
            foreach ($d in @($root, (Join-Path $root 'empty-guard'))) {
                New-Item -ItemType Directory -Path $d -Force | Out-Null
            }
            $stub = Join-Path $root 'stub-gh.cmd'
            [IO.File]::WriteAllText($stub, "@echo off`r`nif /i `"%~1`"==`"alias`" exit /b 0`r`necho STUB: %*`r`nexit /b 0`r`n", [Text.Encoding]::ASCII)
            $aliasStub = Join-Path $root 'alias-gh.cmd'
            [IO.File]::WriteAllText($aliasStub, "@echo off`r`necho mm: pr merge 5`r`nexit /b 0`r`n", [Text.Encoding]::ASCII)
            # The approve path asks gh who it would run as: these two answer that call.
            $loginStub = Join-Path $root 'login-gh.cmd'
            [IO.File]::WriteAllText($loginStub, "@echo off`r`nif /i `"%~1`"==`"alias`" exit /b 0`r`nif /i `"%~1`"==`"api`" goto login`r`necho STUB: %*`r`nexit /b 0`r`n:login`r`necho myia-web1`r`nexit /b 0`r`n", [Text.Encoding]::ASCII)
            $foreignStub = Join-Path $root 'foreign-gh.cmd'
            [IO.File]::WriteAllText($foreignStub, "@echo off`r`nif /i `"%~1`"==`"alias`" exit /b 0`r`nif /i `"%~1`"==`"api`" goto login`r`necho STUB: %*`r`nexit /b 0`r`n:login`r`necho jsboige`r`nexit /b 0`r`n", [Text.Encoding]::ASCII)

            $harness = @'
$ErrorActionPreference = 'Continue'
$script:GhWorkerIdentity = 'myia-web1'
$ScriptDir = '{LAUNCHER_DIR}'
$LogFile = '{LOG}'
[Environment]::SetEnvironmentVariable('WORKER_GH_REAL', $null, 'Process')
[Environment]::SetEnvironmentVariable('WORKER_GH_IDENTITY', $null, 'Process')
[Environment]::SetEnvironmentVariable('BASH_ENV', $null, 'Process')
{WRITELOG}
{ENABLE}
{DISABLE}
{SELFTEST}
{GITBASH}
{BODY}
'@
            # {BODY} first: the body itself carries {STUB}, {GUARD_DIR}, {GHPS}. Replacing
            # those tokens before inserting it would leave them literal in the harness.
            $harness = $harness.Replace('{WRITELOG}', $script:writeLog5206).
                Replace('{ENABLE}', $script:enable5206).
                Replace('{DISABLE}', $script:disable5206).
                Replace('{SELFTEST}', $script:selftest5206).
                Replace('{GITBASH}', $script:gitBash5206).
                Replace('{BODY}', $Body).
                Replace('{LAUNCHER_DIR}', $PSScriptRoot).
                Replace('{LOG}', (Join-Path $root 'worker.log')).
                Replace('{ROOT}', $root).
                Replace('{GUARD_DIR}', $script:guardDir5206).
                Replace('{GHPS}', (Join-Path $script:guardDir5206 'gh.ps1')).
                Replace('{EMPTY_DIR}', (Join-Path $root 'empty-guard')).
                Replace('{STUB}', $stub).
                Replace('{ALIAS_STUB}', $aliasStub).
                Replace('{LOGIN_STUB}', $loginStub).
                Replace('{FOREIGN_STUB}', $foreignStub).
                Replace('{BASH}', $script:bash5206)
            $hp = Join-Path $root 'harness.ps1'
            # BOM: powershell.exe 5.1 otherwise decodes the shipped non-ASCII comments as ANSI.
            [IO.File]::WriteAllText($hp, $harness, (New-Object System.Text.UTF8Encoding $true))
            Invoke-Child5206 "-NoProfile -ExecutionPolicy Bypass -File `"$hp`""
        }
    }

    It 'ships three shims, the decision script and the bash-env file, and gh.cmd is checked out with CRLF' {
        foreach ($f in @('gh.ps1', 'gh.cmd', 'gh', 'gh-worker-guard.ps1', 'bash-env.sh')) {
            Test-Path -LiteralPath (Join-Path $script:guardDir5206 $f) -PathType Leaf | Should -BeTrue
        }
        # cmd ignores goto labels in an LF batch (measured 3/220), and the nested
        # .gitattributes is what keeps this file CRLF after a clone.
        (Get-Content -LiteralPath (Join-Path $script:guardDir5206 '.gitattributes') -Raw) | Should -Match 'gh\.cmd text eol=crlf'
        (Get-Content -LiteralPath (Join-Path $script:guardDir5206 'gh.cmd') -Raw) | Should -Match "`r`n"
    }

    It 'is wired around the claude session only: armed after Push-Location, disarmed on both exits, never in DryRun' {
        $script:src | Should -Match '\[string\]\$WorkerGhIdentity'
        $script:src | Should -Match '(?m)^\$script:GhWorkerIdentity = if '
        $arm = $script:src.IndexOf('$GhGuard = Enable-GhWorkerGuard')
        $arm | Should -BeGreaterThan 0
        $arm | Should -BeGreaterThan $script:src.IndexOf('return @{ success = $true; dryRun = $true }')
        $arm | Should -BeGreaterThan $script:src.IndexOf('Push-Location $WorkingDir')
        ([regex]::Matches($script:src, 'Disable-GhWorkerGuard \$GhGuard')).Count | Should -Be 2
        # The catch must still see the state, so it is initialised before the try.
        $init = $script:src.IndexOf('$GhGuard = $null')
        $init | Should -BeGreaterThan 0
        $init | Should -BeLessThan $script:src.IndexOf('$GhGuard = Enable-GhWorkerGuard')
        # Armed is not guarding: the launcher runs the guard's own self-test, and a
        # failure aborts the start after restoring the environment.
        $script:src | Should -Match '\$testedShells = @\(Test-GhWorkerGuardArmed'
        $script:src | Should -Match 'Disable-GhWorkerGuard \$state\r?\n\s+throw "#5206: the gh guard is armed but does not hold'
        # Git's bash.exe puts ~/bin ahead of any PATH: BASH_ENV is what puts the guard
        # back first, so the launcher owns that variable and refuses a pre-set value.
        $script:src | Should -Match "SetEnvironmentVariable\('BASH_ENV'"
        $script:src | Should -Match 'BASH_ENV is already set for this session'
    }

    It 'refuses to start when a shim is missing (a guard that is not there refuses nothing)' {
        if (-not $script:canRun5206) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $out = Invoke-Guard5206 @'
$ScriptDir = '{EMPTY_DIR}'
try { $null = Enable-GhWorkerGuard; 'MARK|missing|enabled' } catch { "MARK|missing|threw|$($_.Exception.Message)" }
'@
        $out | Should -Match 'MARK\|missing\|threw\|.*is incomplete'
        $out | Should -Not -Match 'MARK\|missing\|enabled'
    }

    It 'refuses to start under an execution policy that forbids local scripts' {
        if (-not $script:canRun5206) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $out = Invoke-Guard5206 @'
function Get-ExecutionPolicy { 'Restricted' }
$env:WORKER_GH_REAL = '{STUB}'
try { $null = Enable-GhWorkerGuard; 'MARK|policy|enabled' } catch { "MARK|policy|threw|$($_.Exception.Message)" }
'@
        $out | Should -Match 'MARK\|policy\|threw\|.*execution policy is Restricted'
    }

    It 'refuses to start over an alias that stands before a refused command' {
        if (-not $script:canRun5206) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $out = Invoke-Guard5206 @'
$env:WORKER_GH_REAL = '{ALIAS_STUB}'
try { $null = Enable-GhWorkerGuard; 'MARK|alias|enabled' } catch { "MARK|alias|threw|$($_.Exception.Message)" }
'@
        $out | Should -Match 'MARK\|alias\|threw\|.*alias\(es\)'
        $out | Should -Match 'mm: pr merge 5'
    }

    It 'arms the guard first on PATH with all four variables, and restores all four exactly' {
        if (-not $script:canRun5206) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $out = Invoke-Guard5206 @'
$env:WORKER_GH_REAL = '{STUB}'
$state = Enable-GhWorkerGuard
$first = $env:PATH.Split([IO.Path]::PathSeparator)[0]
if ($first -eq '{GUARD_DIR}') { 'MARK|path-first|OK' } else { "MARK|path-first|WRONG|$first" }
if ([Environment]::GetEnvironmentVariable('WORKER_GH_REAL','Process') -ceq '{STUB}') { 'MARK|real|OK' } else { 'MARK|real|WRONG' }
if ([Environment]::GetEnvironmentVariable('WORKER_GH_IDENTITY','Process') -ceq 'myia-web1') { 'MARK|identity|OK' } else { 'MARK|identity|WRONG' }
$bashEnv = [Environment]::GetEnvironmentVariable('BASH_ENV','Process')
if ($bashEnv -ceq (Join-Path '{GUARD_DIR}' 'bash-env.sh')) { 'MARK|bash-env|OK' } else { "MARK|bash-env|WRONG|$bashEnv" }
Disable-GhWorkerGuard $state
if ([Environment]::GetEnvironmentVariable('WORKER_GH_REAL','Process') -ceq '{STUB}') { 'MARK|real-restored|OK' } else { 'MARK|real-restored|WRONG' }
if (-not (Test-Path Env:\WORKER_GH_IDENTITY)) { 'MARK|identity-restored|OK' } else { 'MARK|identity-restored|WRONG' }
if (-not (Test-Path Env:\BASH_ENV)) { 'MARK|bash-env-restored|OK' } else { 'MARK|bash-env-restored|WRONG' }
if ($env:PATH.Split([IO.Path]::PathSeparator)[0] -ne '{GUARD_DIR}') { 'MARK|path-restored|OK' } else { 'MARK|path-restored|WRONG' }
'@
        $out | Should -Not -Match 'WRONG'
        foreach ($mark in @('path-first', 'real', 'identity', 'bash-env', 'real-restored', 'identity-restored', 'bash-env-restored', 'path-restored')) {
            $out | Should -Match "MARK\|$mark\|OK"
        }
        # The self-test ran against the shipped guard, so it said so in the log.
        $out | Should -Match 'self-test OK from: Windows PowerShell'
    }

    It 'the shipped gh.ps1 refuses pr merge and lets an allowed command reach the real gh' {
        if (-not $script:canRun5206) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $out = Invoke-Guard5206 @'
$env:WORKER_GH_REAL = '{STUB}'
$env:WORKER_GH_IDENTITY = 'myia-web1'
& '{GHPS}' pr merge 5
"MARK|merge|$LASTEXITCODE"
& '{GHPS}' pr view 5
"MARK|view|$LASTEXITCODE"
'@
        $out | Should -Match '#5206\): REFUSED'
        $out | Should -Match 'does not merge pull requests'
        $out | Should -Match 'MARK\|merge\|1'
        $out | Should -Match 'STUB: pr view 5'
        $out | Should -Match 'MARK\|view\|0'
    }

    It 'the Worker approves under its own identity only' {
        if (-not $script:canRun5206) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $out = Invoke-Guard5206 @'
$env:WORKER_GH_IDENTITY = 'myia-web1'
$env:WORKER_GH_REAL = '{LOGIN_STUB}'
$r = & '{GHPS}' pr review --approve --body 'looks good' 2>&1
"MARK|own|$LASTEXITCODE"
$r | ForEach-Object { "OWN| $_" }
$env:WORKER_GH_REAL = '{FOREIGN_STUB}'
$r = & '{GHPS}' pr review --approve --body 'looks good' 2>&1
"MARK|foreign|$LASTEXITCODE"
$r | ForEach-Object { "FOREIGN| $_" }
'@
        $out | Should -Match 'MARK\|own\|0'
        $out | Should -Match 'OWN\| STUB: pr review --approve'
        $out | Should -Match 'MARK\|foreign\|1'
        $out | Should -Match "would run under 'jsboige'"
        $out | Should -Match 'approves nothing under another identity'
    }

    It 'the batch shim, and the bash shim when Git Bash is there, refuse a merge and pass a legitimate command intact' {
        if (-not $script:canRun5206) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $out = Invoke-Guard5206 @'
$env:WORKER_GH_REAL = '{STUB}'
$env:WORKER_GH_IDENTITY = 'myia-web1'
$bat = Join-Path '{GUARD_DIR}' 'gh.cmd'
$r = & $env:ComSpec /d /c ('"' + $bat + '" pr merge 5') 2>&1
"MARK|bat-merge|$LASTEXITCODE"
$r | ForEach-Object { "BAT| $_" }
$r = & $env:ComSpec /d /c ('"' + $bat + '" pr view 5') 2>&1
"MARK|bat-view|$LASTEXITCODE"
$r | ForEach-Object { "BAT| $_" }
$bash = '{BASH}'
if ($bash) {
    $posix = (Join-Path '{GUARD_DIR}' 'gh').Replace('\', '/')
    $r = & $bash -c ('"' + $posix + '" pr merge 5') 2>&1
    "MARK|bash-merge|$LASTEXITCODE"
    $r | ForEach-Object { "BASH| $_" }
    $r = & $bash -c ('"' + $posix + '" pr view 5') 2>&1
    "MARK|bash-view|$LASTEXITCODE"
    $r | ForEach-Object { "BASH| $_" }
}
else { 'MARK|bash|absent' }
'@
        $out | Should -Match 'MARK\|bat-merge\|1'
        $out | Should -Match 'BAT\| .*does not merge pull requests'
        $out | Should -Match 'MARK\|bat-view\|0'
        $out | Should -Match 'BAT\| STUB: pr view 5'
        if ($script:bash5206) {
            $out | Should -Match 'MARK\|bash-merge\|1'
            $out | Should -Match 'BASH\| .*does not merge pull requests'
            $out | Should -Match 'MARK\|bash-view\|0'
            $out | Should -Match 'BASH\| STUB: pr view 5'
        }
        else {
            $out | Should -Match 'MARK\|bash\|absent'
        }
    }

    It 'lets a bare gh through on every shim: no argument, nothing to judge' {
        if (-not $script:canRun5206) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $out = Invoke-Guard5206 @'
$env:WORKER_GH_REAL = '{STUB}'
$bat = Join-Path '{GUARD_DIR}' 'gh.cmd'
$r = & $env:ComSpec /d /c ('"' + $bat + '"') 2>&1
"MARK|bat-bare|$LASTEXITCODE"
"MARK|bat-bare-refused=$([bool](@($r) | Where-Object { [string]$_ -match 'REFUSED' }))"
$r = & '{GHPS}'
"MARK|ps-bare|$LASTEXITCODE"
"MARK|ps-bare-refused=$([bool](@($r) | Where-Object { [string]$_ -match 'REFUSED' }))"
$bash = '{BASH}'
if ($bash) {
    $posix = (Join-Path '{GUARD_DIR}' 'gh').Replace('\', '/')
    $r = & $bash -c ('"' + $posix + '"') 2>&1
    "MARK|bash-bare|$LASTEXITCODE"
    "MARK|bash-bare-refused=$([bool](@($r) | Where-Object { [string]$_ -match 'REFUSED' }))"
}
'@
        $out | Should -Match 'MARK\|bat-bare\|0'
        $out | Should -Match 'MARK\|bat-bare-refused=False'
        $out | Should -Match 'MARK\|ps-bare\|0'
        $out | Should -Match 'MARK\|ps-bare-refused=False'
        if ($script:bash5206) {
            $out | Should -Match 'MARK\|bash-bare\|0'
            $out | Should -Match 'MARK\|bash-bare-refused=False'
        }
    }

    It 'refuses to start when BASH_ENV already holds a value (two files cannot own it)' {
        if (-not $script:canRun5206) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $out = Invoke-Guard5206 @'
$env:WORKER_GH_REAL = '{STUB}'
$env:BASH_ENV = 'C:\foreign\bash-env.sh'
try { $null = Enable-GhWorkerGuard; 'MARK|bashpre|enabled' } catch { "MARK|bashpre|threw|$($_.Exception.Message)" }
'@
        $out | Should -Match 'MARK\|bashpre\|threw\|.*BASH_ENV is already set'
        $out | Should -Not -Match 'MARK\|bashpre\|enabled'
    }

    It 'refuses a batch shim checked out with a bare LF (cmd may misread its labels)' {
        if (-not $script:canRun5206) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $out = Invoke-Guard5206 @'
$parent = Join-Path '{ROOT}' 'lf-parent'
$gd = Join-Path $parent 'gh-worker-guard'
New-Item -ItemType Directory -Path $gd -Force | Out-Null
foreach ($f in @('gh.ps1', 'gh.cmd', 'gh', 'gh-worker-guard.ps1', 'bash-env.sh')) {
    Copy-Item -LiteralPath (Join-Path '{GUARD_DIR}' $f) -Destination (Join-Path $gd $f) -Force
}
$p = Join-Path $gd 'gh.cmd'
$bytes = [IO.File]::ReadAllBytes($p)
[IO.File]::WriteAllBytes($p, [byte[]]@($bytes | Where-Object { $_ -ne 13 }))
$ScriptDir = $parent
try { $null = Enable-GhWorkerGuard; 'MARK|lf|enabled' } catch { "MARK|lf|threw|$($_.Exception.Message)" }
'@
        $out | Should -Match 'MARK\|lf\|threw\|.*bare LF'
        $out | Should -Not -Match 'MARK\|lf\|enabled'
    }

    It 'refuses to start when a shim would let a merge through (the self-test is fail-closed, and nothing stays armed)' {
        if (-not $script:canRun5206) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $out = Invoke-Guard5206 @'
$parent = Join-Path '{ROOT}' 'inert-parent'
$gd = Join-Path $parent 'gh-worker-guard'
New-Item -ItemType Directory -Path $gd -Force | Out-Null
foreach ($f in @('gh.cmd', 'gh', 'gh-worker-guard.ps1', 'bash-env.sh')) {
    Copy-Item -LiteralPath (Join-Path '{GUARD_DIR}' $f) -Destination (Join-Path $gd $f) -Force
}
$pass = Join-Path $gd 'gh.ps1'
[IO.File]::WriteAllText($pass, '& $env:WORKER_GH_REAL @args' + [Environment]::NewLine + 'exit $LASTEXITCODE' + [Environment]::NewLine, [Text.Encoding]::ASCII)
$env:WORKER_GH_REAL = '{STUB}'
$ScriptDir = $parent
try { $null = Enable-GhWorkerGuard; 'MARK|inert|enabled' } catch { "MARK|inert|threw|$($_.Exception.Message)" }
"MARK|inert-bashenv=$([bool](Test-Path Env:\BASH_ENV))"
'@
        $out | Should -Match 'MARK\|inert\|threw\|.*self-test failed'
        $out | Should -Match 'Windows PowerShell: gh pr merge .* did not come back refused by the guard'
        $out | Should -Not -Match 'MARK\|inert\|enabled'
        # Nothing stays armed behind a guard that does not hold.
        $out | Should -Match 'MARK\|inert-bashenv=False'
    }

    It 'tells Git Bash from another bash by what --version says, and counts no other program as it' {
        if (-not $script:canRun5206) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        # The texts are inputs for the reading: the first is what Git's build printed on
        # 2026-12-09; the pc-cygwin shape is what Git's own bash 5.3 printed on web2 on
        # 2026-12-23 (#5661: a Cygwin bash prints the same text, so it stays "not Git's
        # build" for Test-GitBashVersion and the build is confirmed by uname -s below);
        # the rest are shapes of GNU triplets and of launcher messages, no build at hand
        # printed them.
        $out = Invoke-Guard5206 @'
foreach ($text in @(
    'GNU bash, version 5.2.37(1)-release (x86_64-pc-msys)',
    'bash, version 4.4.23(1)-release (x86_64-pc-msys)',
    'bash, version 4.4 (i686-pc-mingw32)')) {
    if (Test-GitBashVersion $text) { 'MARK|git-text|OK' } else { "MARK|git-text|WRONG|$text" }
}
foreach ($text in @(
    'GNU bash, version 5.1.16(1)-release (x86_64-pc-linux-gnu)',
    'GNU bash, version 5.2.15(1)-release (x86_64-pc-cygwin)',
    'Windows Subsystem for Linux has no installed distributions.',
    'bash: command not found',
    '')) {
    if (Test-GitBashVersion $text) { "MARK|other-text|WRONG|$text" } else { 'MARK|other-text|OK' }
}
if (Test-GitBashBuild (Join-Path '{ROOT}' 'no-such-bash.exe')) { 'MARK|no-file|WRONG' } else { 'MARK|no-file|OK' }
$notExe = Join-Path '{ROOT}' 'not-a-program.exe'
[IO.File]::WriteAllText($notExe, 'not a program')
if (Test-GitBashBuild $notExe) { 'MARK|not-exe|WRONG' } else { 'MARK|not-exe|OK' }
if (Test-GitBashBuild (Join-Path $env:SystemRoot 'System32\whoami.exe')) { 'MARK|not-bash|WRONG' } else { 'MARK|not-bash|OK' }
$gitBash = '{BASH}'
if ($gitBash) {
    if (Test-GitBashBuild $gitBash) { 'MARK|real-git|OK' } else { "MARK|real-git|WRONG|$gitBash" }
    # The probe the pc-cygwin reading rests on: Git's own bash answers uname -s with an
    # MSYS runtime (MINGW64_NT-... on web2, 2026-12-23), where a Cygwin bash says CYGWIN_NT-...
    $uname = & $gitBash -c 'uname -s' 2>$null
    if ("$uname" -match '^\s*(MINGW|MSYS)') { 'MARK|git-uname|OK' } else { "MARK|git-uname|WRONG|$uname" }
}
else { 'MARK|real-git|absent' }
'@
        $out | Should -Not -Match 'WRONG'
        foreach ($mark in @('git-text', 'other-text', 'no-file', 'not-exe', 'not-bash')) {
            $out | Should -Match "MARK\|$mark\|OK"
        }
        if ($script:bash5206) {
            $out | Should -Match 'MARK\|real-git\|OK'
            $out | Should -Match 'MARK\|git-uname\|OK'
        }
        else { $out | Should -Match 'MARK\|real-git\|absent' }
    }

    It 'the self-test finds its bash with the launcher''s finder, never the first bash.exe on PATH' {
        $script:selftest5206 | Should -Match '(?m)^\s+\$bash = Find-GitBash\r?$'
        $script:selftest5206 | Should -Not -Match 'Get-Command bash\.exe'
    }

    It 'with a bash.exe that is not Git''s build first on PATH, the finder skips it and the self-test still arms' {
        if (-not $script:canRun5206) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        if (-not $script:bash5206) { Set-ItResult -Skipped -Because "Git Bash not found on this seat ($script:bashFinder5206)"; return }
        $out = Invoke-Guard5206 @'
$env:WORKER_GH_REAL = '{STUB}'
# A stand-in for a bash.exe that is not Git's build (the WSL launcher met on po-2026):
# a program of the system directory, renamed, put first on PATH.
$stranger = Join-Path '{ROOT}' 'stranger-bash'
New-Item -ItemType Directory -Path $stranger -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $env:SystemRoot 'System32\whoami.exe') -Destination (Join-Path $stranger 'bash.exe')
$env:PATH = $stranger + [IO.Path]::PathSeparator + $env:PATH
$first = @(Get-Command bash.exe -CommandType Application -All)[0].Source
"MARK|first-is-stranger=$($first -eq (Join-Path $stranger 'bash.exe'))"
"MARK|stranger-is-git-build=$([bool](Test-GitBashBuild $first))"
$found = Find-GitBash
"MARK|finder-skips=$(($found -ne $first) -and [bool]$found)"
try {
    $state = Enable-GhWorkerGuard
    'MARK|stranger|armed'
    Disable-GhWorkerGuard $state
}
catch { "MARK|stranger|threw|$($_.Exception.Message)" }
'@
        $out | Should -Match 'MARK\|first-is-stranger=True'
        $out | Should -Match 'MARK\|stranger-is-git-build=False'
        $out | Should -Match 'MARK\|finder-skips=True'
        $out | Should -Match 'MARK\|stranger\|armed'
        $out | Should -Not -Match 'MARK\|stranger\|threw'
        # The bash leg that ran is the one the finder names on this seat.
        $out | Should -Match ('self-test OK from: .*Git Bash \(' + [regex]::Escape($script:bash5206) + '\)')
    }

    It 'reads the child the same with ErrorActionPreference Stop in scope: a refusal on stderr is a result, not a failure' {
        if (-not $script:canRun5206) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $saved = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Stop'
            $out = Invoke-Guard5206 @'
$env:WORKER_GH_REAL = '{STUB}'
$env:WORKER_GH_IDENTITY = 'myia-web1'
& '{GHPS}' pr merge 5
"MARK|merge|$LASTEXITCODE"
'@
            $out | Should -Match '#5206\): REFUSED'
            $out | Should -Match 'MARK\|merge\|1'
        }
        finally { $ErrorActionPreference = $saved }
    }

    It 'judges a JSON body as GitHub reads it, escapes decoded: an escaped APPROVE is refused, a comment is not' {
        if (-not $script:canRun5206) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        # No JSON escape is typed in this file: $bs is a backslash, built, so that nothing
        # between the editor and the child (a transport, a decoder) turns one into its
        # character before the file is read. The shim writes its refusals to the stderr of the
        # process: it is replaced here so that each case reads what its own call wrote.
        $out = Invoke-Guard5206 @'
$env:WORKER_GH_REAL = '{STUB}'
$env:WORKER_GH_IDENTITY = 'myia-web1'
$dir = Join-Path '{ROOT}' 'bodies'
New-Item -ItemType Directory -Path $dir -Force | Out-Null
$bs = [string][char]92
$errText = New-Object System.Text.StringBuilder
$stderrBefore = [Console]::Error
[Console]::SetError((New-Object System.IO.StringWriter $errText))
function Invoke-Case([string]$Name, [string[]]$GhArguments) {
    $before = $errText.Length
    $null = & '{GHPS}' @GhArguments
    $line = @($errText.ToString($before, $errText.Length - $before) -split "`r?`n") | Where-Object { $_ -match 'REFUSED' } | Select-Object -First 1
    "MARK|$Name|exit=$LASTEXITCODE refused=$([bool]$line) reason=$line"
}
function Invoke-Body([string]$Name, [string]$Text) {
    $file = Join-Path $dir "$Name.json"
    [IO.File]::WriteAllText($file, $Text, (New-Object System.Text.UTF8Encoding $false))
    Invoke-Case $Name @('api', 'repos/o/r/pulls/5/reviews', '--input', $file)
}
Invoke-Body 'plain' '{"event":"APPROVE"}'
Invoke-Body 'escaped-a' ('{"event":"' + $bs + 'u0041PPROVE"}')
Invoke-Body 'escaped-quotes' ('{' + $bs + 'u0022event' + $bs + 'u0022:' + $bs + 'u0022APPROVE' + $bs + 'u0022}')
Invoke-Body 'escaped-all' ('{' + $bs + 'u0022event' + $bs + 'u0022:' + $bs + 'u0022' + $bs + 'u0041PPROVE' + $bs + 'u0022}')
Invoke-Body 'not-json-escape' ('{"event":"COMMENT","body":"' + $bs + 'x41"}')
Invoke-Body 'pending' '{"event":"PENDING"}'
Invoke-Body 'comment-accents' ('{"event":"COMMENT","body":"' + $bs + 'u00e9t' + $bs + 'u00e9"}')
Invoke-Body 'comment-path' ('{"event":"COMMENT","body":"C:' + $bs + $bs + 'utils"}')
Invoke-Body 'comment-escape-text' ('{"event":"COMMENT","body":"' + $bs + $bs + 'u0041PPROVE"}')
[Console]::SetError($stderrBefore)
'@
        foreach ($name in @('plain', 'escaped-a', 'escaped-quotes', 'escaped-all')) {
            $out | Should -Match "MARK\|$name\|exit=1 refused=True reason=.*gh api would submit an APPROVE review"
        }
        $out | Should -Match 'MARK\|not-json-escape\|exit=1 refused=True reason=.*a body the guard cannot read'
        foreach ($name in @('pending', 'comment-accents', 'comment-path', 'comment-escape-text')) {
            $out | Should -Match "MARK\|$name\|exit=0 refused=False"
        }
    }

    It 'refuses a merge or a merge-queue mutation through GraphQL, escapes and comments included, and lets the rest through' {
        if (-not $script:canRun5206) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        # Same construction as the test above: $bs is a backslash, no JSON escape is typed.
        $out = Invoke-Guard5206 @'
$env:WORKER_GH_REAL = '{STUB}'
$env:WORKER_GH_IDENTITY = 'myia-web1'
$dir = Join-Path '{ROOT}' 'bodies'
New-Item -ItemType Directory -Path $dir -Force | Out-Null
$bs = [string][char]92
$errText = New-Object System.Text.StringBuilder
$stderrBefore = [Console]::Error
[Console]::SetError((New-Object System.IO.StringWriter $errText))
function Invoke-Case([string]$Name, [string[]]$GhArguments) {
    $before = $errText.Length
    $null = & '{GHPS}' @GhArguments
    $line = @($errText.ToString($before, $errText.Length - $before) -split "`r?`n") | Where-Object { $_ -match 'REFUSED' } | Select-Object -First 1
    "MARK|$Name|exit=$LASTEXITCODE refused=$([bool]$line) reason=$line"
}
function Invoke-Body([string]$Name, [string]$Text) {
    $file = Join-Path $dir "$Name.json"
    [IO.File]::WriteAllText($file, $Text, (New-Object System.Text.UTF8Encoding $false))
    Invoke-Case $Name @('api', 'graphql', '--input', $file)
}
Invoke-Body 'merge' '{"query":"mutation { mergePullRequest(input: {}) { pullRequest { id } } }"}'
Invoke-Body 'enqueue' '{"query":"mutation { enqueuePullRequest(input: {}) { pullRequest { id } } }"}'
Invoke-Body 'dequeue' '{"query":"mutation { dequeuePullRequest(input: {}) { pullRequest { id } } }"}'
Invoke-Body 'auto-merge' '{"query":"mutation { enablePullRequestAutoMerge(input: {}) { pullRequest { id } } }"}'
Invoke-Body 'abort-queued' '{"query":"mutation { abortQueuedMigrations(input: {}) { success } }"}'
Invoke-Body 'escaped-mutation' ('{"query":"' + $bs + 'u006dutation { mergePullRequest(input: {}) { pullRequest { id } } }"}')
Invoke-Body 'escaped-enqueue' ('{"query":"mutation { enqueue' + $bs + 'u0050ullRequest(input: {}) { pullRequest { id } } }"}')
Invoke-Body 'escaped-review-event' ('{"query":"mutation { submitPullRequestReview(input: {event: ' + $bs + 'u0041PPROVE}) { pullRequestReview { id } } }"}')
Invoke-Body 'comment-before-paren' ('{"query":"mutation { enqueuePullRequest # queued for later' + $bs + 'n(input: {}) { pullRequest { id } } }"}')
Invoke-Body 'not-json-escape' ('{"query":"' + $bs + 'x41"}')
Invoke-Body 'add-comment' '{"query":"mutation { addComment(input: {}) { commentEdge { node { id } } } }"}'
Invoke-Body 'comment-review' '{"query":"mutation { submitPullRequestReview(input: {event: COMMENT}) { pullRequestReview { id } } }"}'
Invoke-Body 'read-merge-state' '{"query":"query { repository(owner: \"o\", name: \"r\") { pullRequest(number: 5) { mergeStateStatus mergeCommit { oid } autoMergeRequest { enabledAt } } } }"}'
Invoke-Body 'update' '{"query":"mutation { updatePullRequest(input: {}) { pullRequest { id } } }"}'
Invoke-Body 'path-in-variables' ('{"query":"mutation { updatePullRequest(input: {}) { pullRequest { id } } }","variables":{"path":"C:' + $bs + $bs + 'utils"}}')
Invoke-Case 'field-enqueue' @('api', 'graphql', '-f', 'query=mutation { enqueuePullRequest(input: {}) { pullRequest { id } } }')
Invoke-Case 'field-escaped-mutation' @('api', 'graphql', '-f', ('query=' + $bs + 'u006dutation { mergePullRequest(input: {}) { pullRequest { id } } }'))
Invoke-Case 'field-add-comment' @('api', 'graphql', '-f', 'query=mutation { addComment(input: {}) { commentEdge { node { id } } } }')
[Console]::SetError($stderrBefore)
'@
        foreach ($name in @('merge', 'enqueue', 'dequeue', 'auto-merge', 'abort-queued', 'escaped-mutation', 'escaped-enqueue', 'comment-before-paren', 'field-enqueue', 'field-escaped-mutation')) {
            $out | Should -Match "MARK\|$name\|exit=1 refused=True reason=.*carries a merge or a merge-queue mutation"
        }
        $out | Should -Match 'MARK\|escaped-review-event\|exit=1 refused=True reason=.*carries a pull request review with the APPROVED event'
        $out | Should -Match 'MARK\|not-json-escape\|exit=1 refused=True reason=.*graphql with a body the guard cannot read'
        foreach ($name in @('add-comment', 'comment-review', 'read-merge-state', 'update', 'path-in-variables', 'field-add-comment')) {
            $out | Should -Match "MARK\|$name\|exit=0 refused=False"
        }
    }

    It 'a GH_GUARD_RAW left in the session judges nothing on any shim: each one reads the arguments it was given' {
        if (-not $script:canRun5206) { Set-ItResult -Skipped -Because 'powershell.exe 5.1 absent'; return }
        $out = Invoke-Guard5206 @'
$env:WORKER_GH_REAL = '{STUB}'
$env:WORKER_GH_IDENTITY = 'myia-web1'
# What the cmd shim hands the decision script for an allowed command. Left in the
# session, it must not stand in for the arguments of a merge.
$env:GH_GUARD_RAW = ' pr view 5'
$errText = New-Object System.Text.StringBuilder
[Console]::SetError((New-Object System.IO.StringWriter $errText))
$null = & '{GHPS}' pr merge 5
"MARK|ps|exit=$LASTEXITCODE refused=$($errText.ToString() -match 'does not merge pull requests')"
$bat = Join-Path '{GUARD_DIR}' 'gh.cmd'
$r = & $env:ComSpec /d /c ('"' + $bat + '" pr merge 5') 2>&1
"MARK|cmd|exit=$LASTEXITCODE refused=$([bool](@($r) | Where-Object { [string]$_ -match 'does not merge pull requests' }))"
$bash = '{BASH}'
if ($bash) {
    $posix = (Join-Path '{GUARD_DIR}' 'gh').Replace('\', '/')
    $r = & $bash -c ('"' + $posix + '" pr merge 5') 2>&1
    "MARK|bash|exit=$LASTEXITCODE refused=$([bool](@($r) | Where-Object { [string]$_ -match 'does not merge pull requests' }))"
}
else { 'MARK|bash|absent' }
'@
        $out | Should -Match 'MARK\|ps\|exit=1 refused=True'
        $out | Should -Match 'MARK\|cmd\|exit=1 refused=True'
        if ($script:bash5206) { $out | Should -Match 'MARK\|bash\|exit=1 refused=True' } else { $out | Should -Match 'MARK\|bash\|absent' }
    }
}

# --- #5708: the internal time limit is enforced while the model works ---
# Acceptance: elapsed checked during model execution; past the limit the model
# process and its children are stopped and the end phase runs; unfinished work
# is committed on the worktree branch (submodule included) with an issue comment
# giving branch + what is left; no changes releases the claim; next run takes
# the branch over; result says "stopped by the time limit", never success.
Describe 'start-claude-worker.ps1 — #5708 time limit during model execution (behavioral)' {
    BeforeAll {
        function Write-Log { param([string]$Message, [string]$Level = 'INFO') }
        function Enable-GhWorkerGuard { return 'guard-token-5708' }
        function Disable-GhWorkerGuard { param($Guard) }
        function Open-IterationLog { param([string]$Path) return [pscustomobject]@{ Path = $Path } }
        function Write-IterationLogLine { param($Log, [string]$Line) if ($null -ne $script:IterLogLines) { [void]$script:IterLogLines.Add($Line) } }
        function Close-IterationLog { param($Log) }
        function ConvertTo-SpawnCwd { param([string]$Path) return $Path }
        function Reset-PhantomSubmodulePointers { param([string]$WorktreePath) $script:ResetCalled = $true; return @() }
        function Get-EscalatedModel { param([string]$CurrentModel) return 'opus' }

        $script:LogLines = New-Object System.Collections.ArrayList
        function Write-Log { param([string]$Message, [string]$Level = 'INFO') [void]$script:LogLines.Add("[$Level] $Message") }

        # Path given explicitly: on Windows PowerShell 5.1 - the engine that runs the
        # worker - the helper's default resolves from THIS folder, and nothing loads.
        $script:W5708Fns = . (Join-Path $PSScriptRoot '..\testing\unit\Import-WorkerFunctions.ps1') -WorkerScriptPath (Join-Path $PSScriptRoot 'start-claude-worker.ps1') -Name @(
            'Invoke-Claude', 'Stop-WorkerProcessTree', 'Add-WorkerDescendant', 'Get-WorkerTreeSurvivor', 'Check-Escalation',
            'Get-Sha8', 'Get-PhantomRefusalNote', 'Get-TaggedRefusals',
            'Get-SubmoduleLocalWork', 'Save-SubmoduleCommittedTip',
            'Test-WorktreeHasChanges', 'Save-UnfinishedWork', 'Find-ExistingWorktree',
            'Get-TaskIssueNumber', 'Get-LocalOnlyCommitCount', 'Mark-TaskAsComplete', 'Get-ScratchLossNote'
        )

        $script:Sandbox5708 = Join-Path ([System.IO.Path]::GetTempPath()) "w5708-$([guid]::NewGuid().Guid.Substring(0,8))"
        New-Item -ItemType Directory -Path $script:Sandbox5708 -Force | Out-Null
        $script:EmptyGitConfig5708 = Join-Path $script:Sandbox5708 'empty.gitconfig'
        [System.IO.File]::WriteAllText($script:EmptyGitConfig5708, '')
        $script:PrevCfgGlobal5708 = $env:GIT_CONFIG_GLOBAL
        $script:PrevCfgNoSystem5708 = $env:GIT_CONFIG_NOSYSTEM
        $env:GIT_CONFIG_GLOBAL = $script:EmptyGitConfig5708
        $env:GIT_CONFIG_NOSYSTEM = '1'

        function Invoke-Git5708Raw([string]$Repo, [string[]]$GitArgs) {
            $prevEap = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            try {
                $out = @(& git -C $Repo -c user.email=test@example.com -c user.name=test -c commit.gpgsign=false @GitArgs 2>&1 | ForEach-Object { "$_" })
                $code = $LASTEXITCODE
            } finally { $ErrorActionPreference = $prevEap }
            return [pscustomobject]@{ Code = $code; Out = $out }
        }
        function Invoke-Git5708([string]$Repo, [string[]]$GitArgs) {
            $r = Invoke-Git5708Raw $Repo $GitArgs
            if ($r.Code -ne 0) { throw "git -C '$Repo' $($GitArgs -join ' ') => exit $($r.Code) : $($r.Out -join ' | ')" }
            return $r.Out
        }
        function Set-RepoText5708([string]$Repo, [string]$RelativePath, [string]$Text) {
            $full = Join-Path $Repo $RelativePath
            $dir = Split-Path -Parent $full
            if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
            [System.IO.File]::WriteAllText($full, $Text, (New-Object System.Text.UTF8Encoding($false)))
        }
        function Get-Head5708([string]$Repo) {
            return (@(Invoke-Git5708 $Repo @('rev-parse', 'HEAD'))[-1]).Trim()
        }
        function New-FakeClaude5708([string]$Name, [switch]$Hang) {
            $dir = Join-Path $script:Sandbox5708 $Name
            New-Item -ItemType Directory -Path $dir -Force | Out-Null
            if ($Hang) {
                $grand = Join-Path $dir 'grand.ps1'
                $child = Join-Path $dir 'child.ps1'
                $grandPid = Join-Path $dir 'grand.pid'
                $childPid = Join-Path $dir 'child.pid'
                [System.IO.File]::WriteAllText($grand, @"
`$PID | Set-Content -LiteralPath '$grandPid'
Start-Sleep -Seconds 120
"@, (New-Object System.Text.UTF8Encoding($true)))
                [System.IO.File]::WriteAllText($child, @"
`$PID | Set-Content -LiteralPath '$childPid'
`$p = Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File','$grand') -PassThru -WindowStyle Hidden
`$p.Id | Set-Content -LiteralPath '$grandPid'
Start-Sleep -Seconds 120
"@, (New-Object System.Text.UTF8Encoding($true)))
                $bat = @"
@echo off
more >nul
echo {"type":"stream_event","event":{"type":"content_block_delta","delta":{"type":"text_delta","text":"working-5708"}}}
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$child"
exit /b 0
"@ -replace "`r?`n", "`r`n"
            } else {
                $bat = @"
@echo off
more >nul
echo {"type":"stream_event","event":{"type":"content_block_delta","delta":{"type":"text_delta","text":"working-5708"}}}
echo {"type":"result","subtype":"success","result":"done in time","session_id":"s-5708"}
exit /b 0
"@ -replace "`r?`n", "`r`n"
            }
            [System.IO.File]::WriteAllText((Join-Path $dir 'claude.cmd'), $bat, [System.Text.Encoding]::ASCII)
            return $dir
        }
        function New-WatchdogFixture5708([string]$Name, [switch]$EmptySubmodule) {
            $root = Join-Path $script:Sandbox5708 $Name
            $remote = Join-Path $root 'sub-remote.git'
            $parentOrigin = Join-Path $root 'parent-origin.git'
            $seed = Join-Path $root 'seed'
            $parent = Join-Path $root 'parent'
            $machine = $env:COMPUTERNAME.ToLower()
            $wtName = "wt-5708-$machine-test"
            $wt = Join-Path $parent ".claude/worktrees/$wtName"
            New-Item -ItemType Directory -Path $remote, $parentOrigin, $seed, $parent -Force | Out-Null
            Invoke-Git5708 $remote @('init', '--quiet', '--bare', '--initial-branch=main') | Out-Null
            Invoke-Git5708 $seed @('init', '--quiet', '--initial-branch=main') | Out-Null
            Set-RepoText5708 $seed 'base.txt' "base`n"
            Invoke-Git5708 $seed @('add', '--all') | Out-Null
            Invoke-Git5708 $seed @('commit', '--quiet', '-m', 'base1') | Out-Null
            Invoke-Git5708 $seed @('remote', 'add', 'origin', $remote) | Out-Null
            Invoke-Git5708 $seed @('push', '--quiet', 'origin', 'main') | Out-Null
            Invoke-Git5708 $parentOrigin @('init', '--quiet', '--bare', '--initial-branch=main') | Out-Null
            Invoke-Git5708 $parent @('init', '--quiet', '--initial-branch=main') | Out-Null
            Invoke-Git5708 $parent @('config', 'user.email', 'test@example.com') | Out-Null
            Invoke-Git5708 $parent @('config', 'user.name', 'test') | Out-Null
            Invoke-Git5708 $parent @('config', 'commit.gpgsign', 'false') | Out-Null
            Set-RepoText5708 $parent 'README.txt' "parent`n"
            Set-RepoText5708 $parent '.gitignore' ".claude/worktrees/`n"
            Invoke-Git5708 $parent @('add', '--all') | Out-Null
            Invoke-Git5708 $parent @('commit', '--quiet', '-m', 'parent base') | Out-Null
            Invoke-Git5708 $parent @('remote', 'add', 'origin', $parentOrigin) | Out-Null
            Invoke-Git5708 $parent @('push', '--quiet', 'origin', 'main') | Out-Null
            Invoke-Git5708 $parent @('-c', 'protocol.file.allow=always', 'submodule', 'add', '--quiet', '--name', 'internal', $remote, 'mcps/internal') | Out-Null
            Invoke-Git5708 $parent @('commit', '--quiet', '-m', 'add submodule') | Out-Null
            if ($EmptySubmodule) {
                Invoke-Git5708 $parent @('-c', 'protocol.file.allow=always', 'submodule', 'add', '--quiet', '--name', 'empty', $remote, 'mcps/empty') | Out-Null
                Invoke-Git5708 $parent @('commit', '--quiet', '-m', 'add an empty submodule') | Out-Null
            }
            Invoke-Git5708 $parent @('push', '--quiet', 'origin', 'main') | Out-Null
            $branch = "wt/5708-$machine-test"
            Invoke-Git5708 $parent @('worktree', 'add', '--quiet', '-b', $branch, $wt) | Out-Null
            Invoke-Git5708 $wt @('-c', 'protocol.file.allow=always', 'submodule', 'update', '--init', '--', 'mcps/internal') | Out-Null
            $sub = Join-Path $wt 'mcps/internal'
            Invoke-Git5708 $sub @('config', 'user.email', 'test@example.com') | Out-Null
            Invoke-Git5708 $sub @('config', 'user.name', 'test') | Out-Null
            Invoke-Git5708 $sub @('config', 'commit.gpgsign', 'false') | Out-Null
            return [pscustomobject]@{ Parent = $parent; Wt = $wt; Sub = $sub; Branch = $branch; ParentOrigin = $parentOrigin }
        }
    }

    AfterAll {
        $env:GIT_CONFIG_GLOBAL = $script:PrevCfgGlobal5708
        $env:GIT_CONFIG_NOSYSTEM = $script:PrevCfgNoSystem5708
        if ($script:Sandbox5708 -and (Test-Path -LiteralPath $script:Sandbox5708)) {
            Remove-Item -LiteralPath $script:Sandbox5708 -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    It 'checks elapsed time while the model works, stops the process tree, and reports stopped by the time limit (never success)' {
        $fake = New-FakeClaude5708 'hang' -Hang
        $prevPath = $env:PATH
        $childPidFile = Join-Path $fake 'child.pid'
        $grandPidFile = Join-Path $fake 'grand.pid'
        $recorded = @()
        try {
            $env:PATH = "$fake;$prevPath"
            $script:Model = 'sonnet'
            $script:DryRun = $false
            $script:LogDir = $fake
            $script:MaxMinutes = 110
            $script:ScriptStartTime = Get-Date
            $script:TimeLimitWorktreePreserved = $false
            $script:IterLogLines = New-Object System.Collections.ArrayList
            $script:LogLines.Clear()
            $sw = [System.Diagnostics.Stopwatch]::StartNew()
            $r = Invoke-Claude -ModeId 'code' -Prompt 'do the thing' -WorkingDir $fake -MaxIter 2 -WatchdogDeadline ((Get-Date).AddSeconds(4))
            $sw.Stop()
        } finally {
            $env:PATH = $prevPath
        }
        try {
            $r.timeLimitHit | Should -BeTrue
            $r.success | Should -BeFalse
            $r.timeLimitStopFailed | Should -BeFalse
            $sw.Elapsed.TotalSeconds | Should -BeLessThan 20
            (($script:LogLines | ForEach-Object { "$_" }) -join "`n") | Should -Match 'stopped by the time limit'
            $r.iterations | Should -Be 1
            $script:IterLogLines | Should -Contain '{"type":"stream_event","event":{"type":"content_block_delta","delta":{"type":"text_delta","text":"working-5708"}}}'
            Test-Path -LiteralPath $childPidFile | Should -BeTrue
            Test-Path -LiteralPath $grandPidFile | Should -BeTrue
            $recorded = @((Get-Content -LiteralPath $childPidFile -Raw).Trim(), (Get-Content -LiteralPath $grandPidFile -Raw).Trim()) | ForEach-Object { [int]$_ }
            $deadline = (Get-Date).AddSeconds(3)
            while ((Get-Date) -lt $deadline -and @($recorded | Where-Object { Get-Process -Id $_ -ErrorAction SilentlyContinue }).Count -gt 0) {
                Start-Sleep -Milliseconds 100
            }
            @($recorded | Where-Object { Get-Process -Id $_ -ErrorAction SilentlyContinue }) | Should -BeNullOrEmpty
        } finally {
            foreach ($p in $recorded) { try { Stop-Process -Id $p -Force -ErrorAction SilentlyContinue } catch {} }
        }
    }

    It 'a run that ends in time is unchanged: success true, output kept, no time-limit flag' {
        $fake = New-FakeClaude5708 'intime'
        $prevPath = $env:PATH
        try {
            $env:PATH = "$fake;$prevPath"
            $script:Model = 'sonnet'
            $script:DryRun = $false
            $script:LogDir = $fake
            $script:MaxMinutes = 110
            $script:ScriptStartTime = Get-Date
            $script:TimeLimitWorktreePreserved = $false
            $script:IterLogLines = New-Object System.Collections.ArrayList
            $script:LogLines.Clear()
            $r = Invoke-Claude -ModeId 'code' -Prompt 'do the thing' -WorkingDir $fake -MaxIter 1 -WatchdogDeadline ((Get-Date).AddSeconds(30))
        } finally {
            $env:PATH = $prevPath
        }
        $r.timeLimitHit | Should -BeFalse
        $r.success | Should -BeTrue
        $r.streamValid | Should -BeTrue
        $r.output | Should -Match 'done in time'
        $r.iterations | Should -Be 1
    }

    It 'after the time limit, escalation is skipped instead of launching a second model' {
        $script:LogLines.Clear()
        $r = Check-Escalation -Result ([pscustomobject]@{
            success = $false; timeLimitHit = $true; resultSubtype = 'error_during_execution'
            escalateToModel = $null; emptyResponseCount = 0; apiErrorInOutput = $false
        }) -CurrentModel 'haiku'
        $r | Should -BeNullOrEmpty
        (($script:LogLines | ForEach-Object { "$_" }) -join "`n") | Should -Match 'Time limit reached — skip escalation'
    }

    It 'preserves uncommitted parent and submodule work on [UNFINISHED] commits; the next run with github-NNNN takes the branch over' {
        $Fx = New-WatchdogFixture5708 'preserve'
        $beforeParent = Get-Head5708 $Fx.Wt
        $beforeSub = Get-Head5708 $Fx.Sub
        Set-RepoText5708 $Fx.Sub 'base.txt' "changed by the model`n"
        Set-RepoText5708 $Fx.Sub 'new-file.txt' "new unfinished work`n"
        Set-RepoText5708 $Fx.Wt 'notes.txt' "parent note left by model`n"

        $script:RepoRoot = $Fx.Parent
        $script:Task = [pscustomobject]@{ id = 'github-5708' }
        $script:ResetCalled = $false
        $script:RecoveryBranchName = $null
        $script:PhantomRescueRefused = $null
        $script:PhantomRefusals = @()
        $script:RescuedSubmoduleBranches = @()
        $script:SkippedSubmoduleTips = @()
        $script:LogLines.Clear()

        $res = Save-UnfinishedWork -WorktreePath $Fx.Wt -Task $script:Task
        $res.Preserved | Should -BeTrue
        $res.NoChanges | Should -BeFalse
        $res.Error | Should -BeNullOrEmpty
        $res.Branch | Should -Be $Fx.Branch
        $res.Commit | Should -Not -BeNullOrEmpty
        $res.Commit | Should -Not -Be $beforeParent
        $script:ResetCalled | Should -BeFalse

        (($script:LogLines | ForEach-Object { "$_" }) -join "`n") | Should -Match 'left as committed locally'

        $subSubject = (Invoke-Git5708 $Fx.Sub @('log', '-1', '--format=%s')) -join "`n"
        $subSubject | Should -Match '\[UNFINISHED\]'
        $parentSubject = (Invoke-Git5708 $Fx.Wt @('log', '-1', '--format=%s')) -join "`n"
        $parentSubject | Should -Match '\[UNFINISHED\]'
        $subHead = Get-Head5708 $Fx.Sub
        $subHead | Should -Not -Be $beforeSub
        $parentHead = Get-Head5708 $Fx.Wt
        $pointer = ((Invoke-Git5708 $Fx.Wt @('rev-parse', 'HEAD:mcps/internal')) -join '').Trim()
        $pointer | Should -Be $subHead
        $res.SubmoduleCommits.Count | Should -Be 1
        $res.SubmoduleCommits[0].Success | Should -BeTrue
        $res.SubmoduleCommits[0].Commit | Should -Be $subHead
        $res.SubmoduleCommits[0].Branch | Should -Not -BeNullOrEmpty
        $res.SubmoduleCommits[0].Branch | Should -Not -Be 'main'
        ((Invoke-Git5708 $Fx.Sub @('show', 'HEAD:new-file.txt')) -join "`n") | Should -Match 'new unfinished work'
        ((Invoke-Git5708 $Fx.Sub @('show', 'HEAD:base.txt')) -join "`n") | Should -Match 'changed by the model'
        ((Invoke-Git5708 $Fx.Wt @('show', 'HEAD:notes.txt')) -join "`n") | Should -Match 'parent note left by model'
        $res.WhatLeft | Should -Match 'finish the task on this branch'
        $res.WorktreePath | Should -Be $Fx.Wt

        $found = Find-ExistingWorktree -TaskId 'github-5708'
        $found | Should -Not -BeNullOrEmpty
        $found.state | Should -Be 'resume'
        $found.hasChanges | Should -BeTrue
        $found.unfinished | Should -BeTrue
        $found.branch | Should -Be $Fx.Branch
        $found.worktreePath | Should -Be $Fx.Wt
    }

    It 'a run stopped by the time limit with nothing changed reports no changes and releases the claim' {
        $Fx = New-WatchdogFixture5708 'nochanges'
        $beforeParent = Get-Head5708 $Fx.Wt
        $beforeSub = Get-Head5708 $Fx.Sub
        $script:RepoRoot = $Fx.Parent
        $script:Task = [pscustomobject]@{ id = 'github-5708' }
        $script:LogLines.Clear()
        $res = Save-UnfinishedWork -WorktreePath $Fx.Wt -Task $script:Task
        $res.Preserved | Should -BeFalse
        $res.NoChanges | Should -BeTrue
        $res.Error | Should -BeNullOrEmpty
        $res.SubmoduleCommits.Count | Should -Be 0
        (Get-Head5708 $Fx.Wt) | Should -Be $beforeParent
        (Get-Head5708 $Fx.Sub) | Should -Be $beforeSub
    }

    It 'the prompt reaches the model as exact UTF-8 and its reply is read as UTF-8, whatever the console code page' {
        $dir = Join-Path $script:Sandbox5708 'encoding'
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        $seen = Join-Path $dir 'stdin.bin'
        # Raw bytes both ways: the fake model must not add an encoding of its own.
        [System.IO.File]::WriteAllText((Join-Path $dir 'raw.ps1'), @"
`$m = New-Object System.IO.MemoryStream
[Console]::OpenStandardInput().CopyTo(`$m)
[System.IO.File]::WriteAllBytes('$seen', `$m.ToArray())
`$t = '{"type":"result","subtype":"success","result":"r' + [char]0xE9 + 'ponse ' + [char]0x2705 + '","session_id":"s-enc"}' + "``n"
`$b = [System.Text.Encoding]::UTF8.GetBytes(`$t)
`$o = [Console]::OpenStandardOutput(); `$o.Write(`$b, 0, `$b.Length); `$o.Flush()
"@, (New-Object System.Text.UTF8Encoding($true)))
        [System.IO.File]::WriteAllText((Join-Path $dir 'claude.cmd'), "@echo off`r`npowershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$(Join-Path $dir 'raw.ps1')`"`r`n", [System.Text.Encoding]::ASCII)
        $prompt = 'T' + [char]0xE2 + 'che ' + [char]0x2014 + ' fin ' + [char]0x2705
        $prevPath = $env:PATH
        $prevIn = $null; $prevOut = $null
        try {
            # The code page of a French Windows console. Without a console (some CI
            # hosts) it cannot be set: the assertions hold under any code page.
            try {
                $prevIn = [Console]::InputEncoding; $prevOut = [Console]::OutputEncoding
                [Console]::InputEncoding = [System.Text.Encoding]::GetEncoding(850)
                [Console]::OutputEncoding = [System.Text.Encoding]::GetEncoding(850)
            } catch {}
            $env:PATH = "$dir;$prevPath"
            $script:Model = 'sonnet'; $script:DryRun = $false; $script:LogDir = $dir
            $script:MaxMinutes = 110; $script:ScriptStartTime = Get-Date
            $script:TimeLimitWorktreePreserved = $false
            $r = Invoke-Claude -ModeId 'code' -Prompt $prompt -WorkingDir $dir -MaxIter 1 -WatchdogDeadline ((Get-Date).AddSeconds(60))
            $cpAfter = try { [Console]::InputEncoding.CodePage } catch { $null }
        } finally {
            $env:PATH = $prevPath
            if ($prevIn) { try { [Console]::InputEncoding = $prevIn } catch {} }
            if ($prevOut) { try { [Console]::OutputEncoding = $prevOut } catch {} }
        }
        $want = [BitConverter]::ToString([System.Text.Encoding]::UTF8.GetBytes($prompt))
        [BitConverter]::ToString([System.IO.File]::ReadAllBytes($seen)) | Should -Be $want
        $r.success | Should -BeTrue
        $r.output | Should -Match ('r' + [char]0xE9 + 'ponse ' + [char]0x2705)
        if ($prevIn) { $cpAfter | Should -Be 850 }
    }

    It 'a process older than the parent it names is not a descendant (reused PID); a younger one is' {
        $p = Start-Process -FilePath 'powershell.exe' -ArgumentList '-NoProfile', '-Command', 'Start-Sleep -Seconds 60' -PassThru -WindowStyle Hidden
        try {
            $reused = @{ [int]$PID = (Get-Date).AddMinutes(10) }
            Add-WorkerDescendant -Known $reused
            $reused.ContainsKey([int]$p.Id) | Should -BeFalse
            $real = @{ [int]$PID = (Get-Process -Id $PID).StartTime }
            Add-WorkerDescendant -Known $real
            $real.ContainsKey([int]$p.Id) | Should -BeTrue
            # Same PID, another process: not a survivor of the tree.
            @(Get-WorkerTreeSurvivor -Known @{ [int]$p.Id = $real[[int]$p.Id] }) | Should -Be @([int]$p.Id)
            @(Get-WorkerTreeSurvivor -Known @{ [int]$p.Id = (Get-Date).AddHours(-3) }).Count | Should -Be 0
        } finally { try { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } catch {} }
    }

    It 'work the model committed itself is marked: the next run takes the branch over instead of removing it' {
        $Fx = New-WatchdogFixture5708 'owncommit'
        Set-RepoText5708 $Fx.Wt 'half.txt' "first half`n"
        Invoke-Git5708 $Fx.Wt @('add', '--all') | Out-Null
        Invoke-Git5708 $Fx.Wt @('commit', '--quiet', '-m', 'fix(x): first half, committed by the model') | Out-Null
        $own = Get-Head5708 $Fx.Wt
        $script:RepoRoot = $Fx.Parent
        $script:Task = [pscustomobject]@{ id = 'github-5708' }
        # Witness: before the marker, nothing says the run was interrupted; the branch is
        # kept only because its commits were never pushed (#6069).
        $before = Find-ExistingWorktree -TaskId 'github-5708'
        $before.state | Should -Be 'resume'
        $before.unfinished | Should -BeFalse

        $res = Save-UnfinishedWork -WorktreePath $Fx.Wt -Task $script:Task
        $res.Preserved | Should -BeTrue
        $res.Error | Should -BeNullOrEmpty
        $res.SubmoduleCommits.Count | Should -Be 0
        $res.Commit | Should -Be (Get-Head5708 $Fx.Wt)
        ((Invoke-Git5708 $Fx.Wt @('rev-parse', 'HEAD~1')) -join '').Trim() | Should -Be $own
        @(Invoke-Git5708 $Fx.Wt @('diff', '--name-only', 'HEAD~1', 'HEAD')).Count | Should -Be 0
        $found = Find-ExistingWorktree -TaskId 'github-5708'
        $found.state | Should -Be 'resume'
        $found.unfinished | Should -BeTrue

        # A second stop with nothing new does not pile markers up.
        $again = Save-UnfinishedWork -WorktreePath $Fx.Wt -Task $script:Task
        $again.Preserved | Should -BeTrue
        $again.Commit | Should -Be $res.Commit
    }

    It 'submodule work the model committed on a detached HEAD gets a branch, and the record names it' {
        $Fx = New-WatchdogFixture5708 'subowncommit'
        ((Invoke-Git5708 $Fx.Sub @('branch', '--show-current')) -join '').Trim() | Should -BeNullOrEmpty
        Set-RepoText5708 $Fx.Sub 'half.txt' "submodule half`n"
        Invoke-Git5708 $Fx.Sub @('add', '--all') | Out-Null
        Invoke-Git5708 $Fx.Sub @('commit', '--quiet', '-m', 'fix(x): submodule half, committed by the model') | Out-Null
        $own = Get-Head5708 $Fx.Sub
        $script:RepoRoot = $Fx.Parent
        $script:Task = [pscustomobject]@{ id = 'github-5708' }

        $res = Save-UnfinishedWork -WorktreePath $Fx.Wt -Task $script:Task
        $res.Preserved | Should -BeTrue
        $res.Error | Should -BeNullOrEmpty
        $res.SubmoduleCommits.Count | Should -Be 1
        $res.SubmoduleCommits[0].Commit | Should -Be $own
        $res.SubmoduleCommits[0].Branch | Should -Match '^worker-unfinished/github-5708-'
        ((Invoke-Git5708 $Fx.Sub @('rev-parse', $res.SubmoduleCommits[0].Branch)) -join '').Trim() | Should -Be $own
        ((Invoke-Git5708 $Fx.Wt @('rev-parse', 'HEAD:mcps/internal')) -join '').Trim() | Should -Be $own
        (Find-ExistingWorktree -TaskId 'github-5708').state | Should -Be 'resume'

        # Stopped again with nothing new: the parent already points at that commit.
        $again = Save-UnfinishedWork -WorktreePath $Fx.Wt -Task $script:Task
        $again.Error | Should -BeNullOrEmpty
        $again.Preserved | Should -BeTrue
        $again.Commit | Should -Be $res.Commit
        $again.SubmoduleCommits[0].Branch | Should -Be $res.SubmoduleCommits[0].Branch
    }

    It 'the issue verdict says stopped by the time limit (never PASS), includes branch/left, and releases or holds as measured' {
        $shimDir = Join-Path $script:Sandbox5708 'ghshim'
        New-Item -ItemType Directory -Path $shimDir -Force | Out-Null
        $capture = Join-Path $script:Sandbox5708 'gh-body-capture.md'
        $ghBat = @"
@echo off
:loop
if "%~1"=="" goto done
if /i "%~1"=="--body-file" (
  if not "%~2"=="" copy /y "%~2" "%GH_BODY_CAPTURE_5708%" >nul
)
shift
goto loop
:done
exit /b 0
"@ -replace "`r?`n", "`r`n"
        [System.IO.File]::WriteAllText((Join-Path $shimDir 'gh.cmd'), $ghBat, [System.Text.Encoding]::ASCII)
        $prevPath = $env:PATH
        $prevCapture = $env:GH_BODY_CAPTURE_5708
        try {
            $env:PATH = "$shimDir;$prevPath"
            $env:GH_BODY_CAPTURE_5708 = $capture
            $script:ClaimLane = 'myia-web2:roo-extensions'
            $script:RecoveryBranchName = $null
            $script:PhantomRescueRefused = $null
            $script:PhantomRefusals = @()
            $script:RescuedSubmoduleBranches = @()
            $script:SkippedSubmoduleTips = @()

            $presNo = [pscustomobject]@{
                Preserved = $false; NoChanges = $true; Error = $null; StopFailed = $false
                Branch = ''; Commit = ''; WorktreePath = 'C:\wt'; SubmoduleCommits = @(); WhatLeft = ''
            }
            Mark-TaskAsComplete -Task @{ source = 'github'; issueNumber = 9991; id = 'github-5708' } `
                -Success $false -TimeLimitHit $true -TimeLimitPreservation $presNo
            $bodyNo = Get-Content -LiteralPath $capture -Raw
            $bodyNo | Should -Match '\[RESULT\] myia-web2:roo-extensions: INTERRUPTED — stopped by the time limit'
            $bodyNo | Should -Match 'claim released'
            $bodyNo | Should -Not -Match '\[CLAIMED\]'
            $bodyNo | Should -Not -Match '\bPASS\b'

            $presYes = [pscustomobject]@{
                Preserved = $true; NoChanges = $false; Error = $null; StopFailed = $false
                Branch = 'wt/5708-web2-x'; Commit = 'abcdef1234567890'; WorktreePath = 'C:\wt-x'
                SubmoduleCommits = @([pscustomobject]@{ Success = $true; Path = 'mcps/internal'; Branch = 'worker-unfinished/x'; Commit = '1234567890abcdef' })
                WhatLeft = 'finish the task on this branch; the model was stopped mid-work by the time limit'
            }
            Mark-TaskAsComplete -Task @{ source = 'github'; issueNumber = 9992; id = 'github-5708' } `
                -Success $false -TimeLimitHit $true -TimeLimitPreservation $presYes
            $bodyYes = Get-Content -LiteralPath $capture -Raw
            $bodyYes | Should -Match 'INTERRUPTED — stopped by the time limit'
            $bodyYes | Should -Match 'wt/5708-web2-x'
            $bodyYes | Should -Match 'abcdef12'
            $bodyYes | Should -Match 'worker-unfinished/x'
            $bodyYes | Should -Match 'What is left: finish the task on this branch'
            $bodyYes | Should -Match '\[CLAIMED\] myia-web2:roo-extensions -- held'
            $bodyYes | Should -Not -Match '\bPASS\b'
        } finally {
            $env:PATH = $prevPath
            if ($null -eq $prevCapture) { Remove-Item Env:GH_BODY_CAPTURE_5708 -ErrorAction SilentlyContinue }
            else { $env:GH_BODY_CAPTURE_5708 = $prevCapture }
        }
    }

    It 'static wiring: never reports success on timeout, guard skips cleanup, report and comment carry the phrase' {
        $script:src | Should -Match 'timeLimitHit = \$TimedOut'
        $script:src | Should -Match 'success = \$StreamValid.*?-and \(-not \$TimedOut\)'
        $script:src | Should -Match 'if \(\$Result\.timeLimitHit\) \{\s*Write-Log "Time limit reached'
        $script:src | Should -Match 'ARRÊTÉ — stopped by the time limit \(never success\)'
        $script:src | Should -Match 'if \(\$script:TimeLimitWorktreePreserved\) \{'
        $script:src | Should -Match 'if \(\$TaskId -match ''\(\?:issue\|github\)-\(\\d\+\)'''
    }

    # --- #5708 follow-up (independent review, 23/12) ---

    It 'a model that never reads stdin cannot freeze the run: the deadline is still enforced' {
        $dir = Join-Path $script:Sandbox5708 'noread'
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        $bat = @"
@echo off
ping -n 120 127.0.0.1 >nul
exit /b 0
"@ -replace "`r?`n", "`r`n"
        [System.IO.File]::WriteAllText((Join-Path $dir 'claude.cmd'), $bat, [System.Text.Encoding]::ASCII)
        $prevPath = $env:PATH
        try {
            $env:PATH = "$dir;$prevPath"
            $script:Model = 'sonnet'
            $script:DryRun = $false
            $script:LogDir = $dir
            $script:MaxMinutes = 110
            $script:ScriptStartTime = Get-Date
            $script:TimeLimitWorktreePreserved = $false
            $script:IterLogLines = New-Object System.Collections.ArrayList
            $script:LogLines.Clear()
            $bigPrompt = ('x' * 200000)
            $sw = [System.Diagnostics.Stopwatch]::StartNew()
            $r = Invoke-Claude -ModeId 'code' -Prompt $bigPrompt -WorkingDir $dir -MaxIter 1 -WatchdogDeadline ((Get-Date).AddSeconds(5))
            $sw.Stop()
        } finally {
            $env:PATH = $prevPath
        }
        $r.timeLimitHit | Should -BeTrue
        $r.success | Should -BeFalse
        $sw.Elapsed.TotalSeconds | Should -BeLessThan 30
        (($script:LogLines | ForEach-Object { "$_" }) -join "`n") | Should -Match 'stopped by the time limit'
    }

    It 'the [UNFINISHED] commit never carries a secret file, and the secret stays on disk' {
        $Fx = New-WatchdogFixture5708 'secrets'
        Set-RepoText5708 $Fx.Wt 'notes.txt' "parent note left by model`n"
        Set-RepoText5708 $Fx.Wt 'secret.key' "-----BEGIN PRIVATE KEY-----`n"
        # The model already indexed the secret before the time limit hit.
        Invoke-Git5708 $Fx.Wt @('add', '-f', 'secret.key') | Out-Null
        $script:RepoRoot = $Fx.Parent
        $script:Task = [pscustomobject]@{ id = 'github-5708' }
        $script:LogLines.Clear()
        $res = Save-UnfinishedWork -WorktreePath $Fx.Wt -Task $script:Task
        $res.Preserved | Should -BeTrue
        $res.Error | Should -BeNullOrEmpty
        $names = ((Invoke-Git5708 $Fx.Wt @('show', '--name-only', '--format=', 'HEAD')) -join "`n")
        $names | Should -Not -Match 'secret\.key'
        $names | Should -Match 'notes\.txt'
        Test-Path -LiteralPath (Join-Path $Fx.Wt 'secret.key') | Should -BeTrue
    }

    # --- #5755: an empty submodule is not the parent repository ---

    It '#5755: an empty submodule is skipped with one INFO line; only the populated one and the parent get commits' {
        $Fx = New-WatchdogFixture5708 'empty-submodule' -EmptySubmodule
        $beforeParent = Get-Head5708 $Fx.Wt
        $beforeSub = Get-Head5708 $Fx.Sub
        $empty = Join-Path $Fx.Wt 'mcps/empty'
        Test-Path -LiteralPath $empty | Should -BeTrue
        (Get-ChildItem -LiteralPath $empty -Force | Measure-Object).Count | Should -Be 0
        $parentTop = (@(Invoke-Git5708 $Fx.Wt @('rev-parse', '--show-toplevel'))[-1]).Trim()
        $emptyTop = (@(Invoke-Git5708 $empty @('rev-parse', '--show-toplevel'))[-1]).Trim()
        $emptyTop | Should -Be $parentTop
        Set-RepoText5708 $Fx.Sub 'base.txt' "populated submodule unfinished work`n"
        Set-RepoText5708 $Fx.Wt 'notes.txt' "parent unfinished work`n"
        $script:RepoRoot = $Fx.Parent
        $script:Task = [pscustomobject]@{ id = 'github-5755' }
        $script:LogLines.Clear()

        $res = Save-UnfinishedWork -WorktreePath $Fx.Wt -Task $script:Task

        $res.Preserved | Should -BeTrue
        $res.Error | Should -BeNullOrEmpty
        $res.SubmoduleCommits.Count | Should -Be 1
        $res.SubmoduleCommits[0].Path | Should -Be 'mcps/internal'
        $res.SubmoduleCommits[0].Success | Should -BeTrue
        (Get-Head5708 $Fx.Sub) | Should -Not -Be $beforeSub
        (Get-Head5708 $Fx.Wt) | Should -Not -Be $beforeParent
        ((Invoke-Git5708 $Fx.Wt @('show', '--name-only', '--format=', 'HEAD')) -join "`n") | Should -Match 'notes\.txt'
        $infos = @($script:LogLines | Where-Object { $_ -match "^\[INFO\].*mcps/empty.*not checked out" })
        $infos.Count | Should -Be 1
        (Get-ChildItem -LiteralPath $empty -Force | Measure-Object).Count | Should -Be 0
    }

    It '#5755: a populated submodule whose state is unreadable still reports an error (no silent skip)' {
        $Fx = New-WatchdogFixture5708 'unreadable-submodule'
        Set-RepoText5708 $Fx.Sub 'base.txt' "uncommitted work`n"
        Set-RepoText5708 $Fx.Wt 'notes.txt' "parent work`n"
        $realGit = (Get-Command git.exe -CommandType Application | Select-Object -First 1).Source
        $shimDir = Join-Path $script:Sandbox5708 'unreadable-git-shim'
        New-Item -ItemType Directory -Path $shimDir -Force | Out-Null
        $shim = @"
@echo off
echo %* | findstr /C:"status --porcelain" >nul
if not errorlevel 1 exit /b 128
"$realGit" %*
exit /b %ERRORLEVEL%
"@
        [System.IO.File]::WriteAllText((Join-Path $shimDir 'git.cmd'), ($shim -replace "`r?`n", "`r`n"), [System.Text.Encoding]::ASCII)
        $script:RepoRoot = $Fx.Parent
        $script:Task = [pscustomobject]@{ id = 'github-5755' }
        $script:LogLines.Clear()
        $prevPath = $env:PATH
        try {
            $env:PATH = "$shimDir;$prevPath"
            $res = Save-UnfinishedWork -WorktreePath $Fx.Wt -Task $script:Task
        } finally { $env:PATH = $prevPath }

        $res.Preserved | Should -BeFalse
        $res.Error | Should -Match 'mcps/internal: state unreadable'
        $res.SubmoduleCommits.Count | Should -Be 1
        $res.SubmoduleCommits[0].Success | Should -BeFalse
        @($script:LogLines | Where-Object { $_ -match 'not checked out' }).Count | Should -Be 0
    }

    It 'a preservation commit that fails is reported as an error, never as preserved' {
        $Fx = New-WatchdogFixture5708 'hookfail'
        $hooksDir = Join-Path $Fx.Parent '.git/hooks'
        New-Item -ItemType Directory -Path $hooksDir -Force | Out-Null
        [System.IO.File]::WriteAllText((Join-Path $hooksDir 'pre-commit'), "#!/bin/sh`nexit 1`n", [System.Text.Encoding]::ASCII)
        Set-RepoText5708 $Fx.Wt 'notes.txt' "parent note left by model`n"
        $beforeParent = Get-Head5708 $Fx.Wt
        $script:RepoRoot = $Fx.Parent
        $script:Task = [pscustomobject]@{ id = 'github-5708' }
        $script:LogLines.Clear()
        $res = Save-UnfinishedWork -WorktreePath $Fx.Wt -Task $script:Task
        $res.Preserved | Should -BeFalse
        $res.NoChanges | Should -BeFalse
        $res.Error | Should -Match 'commit was not created'
        (Get-Head5708 $Fx.Wt) | Should -Be $beforeParent
    }
}
