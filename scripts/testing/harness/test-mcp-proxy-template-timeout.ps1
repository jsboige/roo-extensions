<#
.SYNOPSIS
    Static harness for the mcp-proxy template's TBXark hop timeout (#1357 AC#1, #5799).
.DESCRIPTION
    docker/mcp-proxy/config.template.json carries the TBXark upstream hop
    timeout for roo-state-manager as a JSON DURATION STRING:

        "timeout": "780s"

    The FORM of that value follows the version of the base image, and each
    version refuses the other's form (measured 25/12 on ai-01, #5799):

      * base v0.43.2 (the image deployed on 2026-02-28) decodes `timeout`
        into a Go time.Duration, i.e. a NUMBER OF NANOSECONDS. A string
        makes the proxy crash-loop at load:

            json: cannot unmarshal string into Go struct field
            MCPClientConfigV2.mcpServers.timeout of type time.Duration

      * base v1.8.0 (published 2026-12-10, the one now PINNED by the
        relay Dockerfile) refuses a number:

            duration must be a string like "30s", got 900000000000

    #3083 shipped the template with "5m" (a string) and #3839 fixed it to
    the numeric 780000000000; #5799 moves it back to a string, because the
    base moved. Nothing pinned the base version, so the very next rebuild
    could reintroduce the other form and nobody would notice until a proxy
    died at start-up.

    This harness reads the REAL template, parses it, and validates it against
    a single predicate that is ALSO run against mutated copies (number form,
    too-small, missing, unparsable). A guard that only ever sees the good
    file proves nothing -- the mutation cases are what show the predicate can
    fail.

    It also pins the ladder invariant the 2026-09-24 decision established: the
    TBXark hop must OUTLAST the innermost guard, the roosync_dashboard tool
    budget (720 s, mcps/internal/.../tools/registry.ts), so a slow call is cut
    by the inner layer with its own message and never masked by the outer one.

    It also pins the relay transportType: both relay entries (sk-agent,
    roo-state-manager) must declare "streamable-http" exactly like the live
    config does (#1357 gap -- without it, a deploy from the template alone
    silently falls back to the default transport). The comparison is
    case-strict (-cne: PowerShell -ne ignores case), and a relay entry that
    is absent outright reports SERVER-MISSING rather than a misleading
    PARSE-ERROR (review follow-up on #4743).

    The timeout predicate is applied to BOTH relay entries. #4718 gave
    sk-agent its own 900 s timeout and, until this change, nothing pinned it:
    a second field no guard reads is a value the next edit can delete in
    silence (point 3 of the review of #4718). Each entry carries its own
    floor -- roo-state-manager must outlast the 720 s inner budget, sk-agent
    must honour #1357's 5 min chain budget -- and a relay entry that is
    absent outright reports SERVER-MISSING, like the transport predicate.

    Test 4b pins the PATH of the roo-state-manager hop. The host proxy on
    :9091 (sparfenyuk) serves each named server under /servers/<name>/mcp
    and answers 404 on /<name>/mcp, the form of the TBXark proxy it
    replaced. The template kept the old form while the live config had the
    new one (measured 31/12 on ai-01): a deploy from the template would
    have cut roo-state-manager for every remote client, with no error at
    load. sk-agent is not concerned: it is its own server, on /mcp.

    Test 5 pins the OTHER half of #5799: the base image version. The form
    above is only correct for a v1.x base, so the Dockerfile must pin its
    base by TAG AND DIGEST, and the version it pins decides the form the
    template has to carry. A floating `:latest` is exactly what let the
    defect reach a rebuild.

    Static (JSON in, verdict out), so ubuntu-latest is fine.
#>

$ErrorActionPreference = 'Stop'

$TemplateRel = 'docker/mcp-proxy/config.template.json'
$TemplatePath = Join-Path $PSScriptRoot "../../../$TemplateRel"
$DockerfileRel = 'docker/mcp-proxy/Dockerfile'
$DockerfilePath = Join-Path $PSScriptRoot "../../../$DockerfileRel"
$InnerBudgetNs = 720000000000   # roosync_dashboard 720 s (registry.ts), the innermost guard
$ChainBudgetNs = 300000000000   # #1357: 5 min across the chain (default, not a hard cap)
# Every relay entry MUST declare a timeout, and must clear its own floor.
$RelayTimeoutFloors = @{ 'roo-state-manager' = $InnerBudgetNs; 'sk-agent' = $ChainBudgetNs }
$RelayTimeoutServers = [string[]]@('sk-agent', 'roo-state-manager')

$TestsPassed = 0
$TestsFailed = 0

function Assert-Equal {
    param([string]$TestName, $Expected, $Actual)
    if ("$Expected" -eq "$Actual") {
        Write-Host "  PASS: $TestName (expected=$Expected, got=$Actual)" -ForegroundColor Green
        $script:TestsPassed++
    } else {
        Write-Host "  FAIL: $TestName (expected=$Expected, got=$Actual)" -ForegroundColor Red
        $script:TestsFailed++
    }
}

# ============================================================================
# Go duration parsing. The base decodes `timeout` with time.ParseDuration,
# so the harness decodes it the same way: a chain of decimal numbers, each
# with a unit suffix (ns, us, ms, s, m, h). "780s" and "13m" are the same
# 13 min; "780" alone is not a duration at all.
# ============================================================================
function ConvertFrom-GoDuration {
    param([string]$Text)
    $result = @{ Ok = $false; Ns = 0.0 }
    if ([string]::IsNullOrWhiteSpace($Text)) { return $result }
    if ($Text -notmatch '^\d+(\.\d+)?(ns|us|\u00b5s|ms|s|m|h)((\d+(\.\d+)?(ns|us|\u00b5s|ms|s|m|h)))*$') { return $result }
    $total = 0.0
    foreach ($m in [regex]::Matches($Text, '(\d+(\.\d+)?)(ns|us|\u00b5s|ms|s|m|h)')) {
        $n = [double]$m.Groups[1].Value
        $unit = $m.Groups[3].Value
        # the micro sign is written as a code point: a non-ASCII literal in the source
        # would be misread by Windows PowerShell 5.1 (no BOM -> ANSI).
        $micro = ([string][char]0x00B5) + 's'
        if ($unit -eq 'ns') { $total += $n }
        elseif ($unit -eq 'us' -or $unit -eq $micro) { $total += $n * 1e3 }
        elseif ($unit -eq 'ms') { $total += $n * 1e6 }
        elseif ($unit -eq 's') { $total += $n * 1e9 }
        elseif ($unit -eq 'm') { $total += $n * 6e10 }
        elseif ($unit -eq 'h') { $total += $n * 3.6e12 }
    }
    $result.Ok = $true
    $result.Ns = $total
    return $result
}

# ============================================================================
# The predicate under test: read a template file, return a verdict string.
# OK | SERVER-MISSING | MISSING | NOT-A-STRING | NOT-A-DURATION
# | NOT-POSITIVE | BELOW-BUDGET | PARSE-ERROR
# ============================================================================
function Get-TimeoutVerdict {
    param([string]$Path, [string]$ServerName)
    if (-not (Test-Path $Path)) { return 'PARSE-ERROR' }
    $raw = [System.IO.File]::ReadAllText((Resolve-Path $Path))
    $obj = $null
    try { $obj = $raw | ConvertFrom-Json } catch { return 'PARSE-ERROR' }
    if ($null -eq $obj.mcpServers) { return 'PARSE-ERROR' }
    # An absent entry is not a parse failure -- same verdict as the transport
    # predicate, so a deleted relay is never reported as a malformed file.
    $entry = $obj.mcpServers.$ServerName
    if ($null -eq $entry) { return 'SERVER-MISSING' }

    # ConvertFrom-Json maps a JSON number to Int64/Double/Decimal and a JSON
    # string to String -- so the type IS the check the Go decoder makes. On a
    # v1.x base the STRING is the accepted form: a number is the defect.
    $v = $entry.timeout
    if ($null -eq $v) { return 'MISSING' }
    if (-not ($v -is [string])) { return 'NOT-A-STRING' }
    $dur = ConvertFrom-GoDuration $v
    if (-not $dur.Ok) { return 'NOT-A-DURATION' }
    if ($dur.Ns -le 0) { return 'NOT-POSITIVE' }
    $floor = $script:RelayTimeoutFloors[$ServerName]
    if ($null -ne $floor -and $dur.Ns -lt $floor) { return 'BELOW-BUDGET' }
    return 'OK'
}

# ============================================================================
# Test 1: the real template is valid
# ============================================================================
Write-Host "=== Test 1: the shipped template ($TemplateRel) ===" -ForegroundColor Cyan

if (-not (Test-Path $TemplatePath)) {
    Write-Host "  FAIL: template not found at $TemplatePath -- moved or renamed?" -ForegroundColor Red
    exit 1
}
foreach ($relay in $RelayTimeoutServers) {
    Assert-Equal "shipped template timeout [$relay]" 'OK' (Get-TimeoutVerdict $TemplatePath $relay)
}

# Report the live values so a legitimate ladder change is visible in the log.
# Guarded: on a defective template the field may be a number, and an unguarded
# conversion would throw and abort before the mutation cases below run.
$parsed = Get-Content $TemplatePath -Raw | ConvertFrom-Json
foreach ($relay in $RelayTimeoutServers) {
    $live = $parsed.mcpServers.$relay.timeout
    $dur = ConvertFrom-GoDuration "$live"
    if ($dur.Ok) {
        Write-Host ("  info: {0} timeout = '{1}' ({2} s, floor {3} s)" -f `
            $relay, $live, [math]::Round([double]$dur.Ns / 1e9, 1), [math]::Round([double]$RelayTimeoutFloors[$relay] / 1e9, 0))
    } else {
        Write-Host "  info: $relay timeout = '$live' (not a duration string -- the #5799 defect)" -ForegroundColor Yellow
    }
}

# ============================================================================
# Test 2: the predicate discriminates (mutation cases)
# Each case writes a mutated copy and asserts the SAME predicate reacts.
# ============================================================================
Write-Host "`n=== Test 2: mutation cases (the predicate must fail these) ===" -ForegroundColor Cyan

$tmpDir = [System.IO.Path]::GetTempPath()

# Mutations are built from a canonical GOOD snippet, not from the live file:
# if the live file were already broken, mutations derived from it would be
# meaningless and Test 2 would fail for the wrong reason. Test 1 judges the
# real file; Test 2 judges the predicate -- the two stay independent.
$canonical = @'
{
  "mcpServers": {
    "searxng": { "command": "npx", "args": ["-y", "searxng-mcp"] },
    "sk-agent": {
      "url": "http://host.docker.internal:8100/mcp",
      "transportType": "streamable-http",
      "timeout": "900s"
    },
    "roo-state-manager": {
      "url": "http://host.docker.internal:9091/servers/roo-state-manager/mcp",
      "transportType": "streamable-http",
      "timeout": "780s"
    }
  }
}
'@

# Mutants are built by re-serialization, so no dangling comma can turn a
# semantic case into PARSE-ERROR (the #4743 review lesson). -Value keeps its
# PowerShell type: passing 0 (int) and '240s' (string) exercises two
# different verdicts, which is the point of the table.
function New-MutantDoc {
    param(
        [Parameter(Mandatory = $true)][string]$ServerName,
        [string]$Prop,
        $Value,
        [switch]$RemoveProp,
        [switch]$RemoveEntry
    )
    $doc = $canonical | ConvertFrom-Json
    if ($RemoveEntry) {
        $doc.mcpServers.PSObject.Properties.Remove($ServerName)
    } elseif ($RemoveProp) {
        $doc.mcpServers.$ServerName.PSObject.Properties.Remove($Prop)
    } else {
        $doc.mcpServers.$ServerName.$Prop = $Value
    }
    return ($doc | ConvertTo-Json -Depth 10)
}

$cases = @(
    @{ Name = 'sk-agent timeout 900000000000 (number form, refused by v1.x)'; Server = 'sk-agent'; Verdict = 'NOT-A-STRING';   Doc = (New-MutantDoc -ServerName 'sk-agent' -Prop 'timeout' -Value 900000000000) },
    @{ Name = 'sk-agent timeout "abc"';                     Server = 'sk-agent'; Verdict = 'NOT-A-DURATION'; Doc = (New-MutantDoc -ServerName 'sk-agent' -Prop 'timeout' -Value 'abc') },
    @{ Name = 'sk-agent timeout "0s"';                      Server = 'sk-agent'; Verdict = 'NOT-POSITIVE';   Doc = (New-MutantDoc -ServerName 'sk-agent' -Prop 'timeout' -Value '0s') },
    @{ Name = 'sk-agent timeout "240s" (< 5 min chain)';     Server = 'sk-agent'; Verdict = 'BELOW-BUDGET';   Doc = (New-MutantDoc -ServerName 'sk-agent' -Prop 'timeout' -Value '240s') },
    @{ Name = 'sk-agent timeout removed';                   Server = 'sk-agent'; Verdict = 'MISSING';        Doc = (New-MutantDoc -ServerName 'sk-agent' -Prop 'timeout' -RemoveProp) },
    @{ Name = 'sk-agent entry removed';                     Server = 'sk-agent'; Verdict = 'SERVER-MISSING'; Doc = (New-MutantDoc -ServerName 'sk-agent' -RemoveEntry) },
    @{ Name = 'rsm timeout 780000000000 (number form)';     Server = 'roo-state-manager'; Verdict = 'NOT-A-STRING';   Doc = (New-MutantDoc -ServerName 'roo-state-manager' -Prop 'timeout' -Value 780000000000) },
    @{ Name = 'rsm timeout "780" (no unit)';                Server = 'roo-state-manager'; Verdict = 'NOT-A-DURATION'; Doc = (New-MutantDoc -ServerName 'roo-state-manager' -Prop 'timeout' -Value '780') },
    @{ Name = 'rsm timeout "0s"';                          Server = 'roo-state-manager'; Verdict = 'NOT-POSITIVE';   Doc = (New-MutantDoc -ServerName 'roo-state-manager' -Prop 'timeout' -Value '0s') },
    @{ Name = 'rsm timeout "600s" (< 720 s inner)';         Server = 'roo-state-manager'; Verdict = 'BELOW-BUDGET';   Doc = (New-MutantDoc -ServerName 'roo-state-manager' -Prop 'timeout' -Value '600s') },
    @{ Name = 'rsm timeout removed';                        Server = 'roo-state-manager'; Verdict = 'MISSING';        Doc = (New-MutantDoc -ServerName 'roo-state-manager' -Prop 'timeout' -RemoveProp) },
    @{ Name = 'rsm entry removed';                          Server = 'roo-state-manager'; Verdict = 'SERVER-MISSING'; Doc = (New-MutantDoc -ServerName 'roo-state-manager' -RemoveEntry) },
    @{ Name = 'truncated JSON';                             Server = 'roo-state-manager'; Verdict = 'PARSE-ERROR';    Doc = $canonical.Substring(0, [math]::Floor($canonical.Length / 2)) }
)

$mutPath = Join-Path $tmpDir 'mcp-proxy-template-timeout.mutant.json'
foreach ($c in $cases) {
    [System.IO.File]::WriteAllText($mutPath, $c.Doc, [System.Text.UTF8Encoding]::new($false))
    Assert-Equal ("{0} [{1}]" -f $c.Name, $c.Server) $c.Verdict (Get-TimeoutVerdict $mutPath $c.Server)
}
[System.IO.File]::Delete($mutPath)

# ============================================================================
# Test 2b: the predicate must react to a mutation of the SHIPPED template, not
# only to mutants written from a canonical snippet. Deleting sk-agent's
# timeout from the real file is exactly the regression this guard exists for,
# and until this change the guard reported 16/16 PASS on that mutant. The
# template on disk is only READ here (its mtime is printed as the witness).
# ============================================================================
Write-Host "`n=== Test 2b: mutation of the shipped template itself ===" -ForegroundColor Cyan

$shippedNoSk = Get-Content $TemplatePath -Raw | ConvertFrom-Json
$shippedNoSk.mcpServers.'sk-agent'.PSObject.Properties.Remove('timeout')
[System.IO.File]::WriteAllText($mutPath, ($shippedNoSk | ConvertTo-Json -Depth 10), [System.Text.UTF8Encoding]::new($false))
Assert-Equal 'shipped template minus sk-agent timeout [sk-agent]' 'MISSING' (Get-TimeoutVerdict $mutPath 'sk-agent')

$shippedNoRsm = Get-Content $TemplatePath -Raw | ConvertFrom-Json
$shippedNoRsm.mcpServers.'roo-state-manager'.PSObject.Properties.Remove('timeout')
[System.IO.File]::WriteAllText($mutPath, ($shippedNoRsm | ConvertTo-Json -Depth 10), [System.Text.UTF8Encoding]::new($false))
Assert-Equal 'shipped template minus rsm timeout [roo-state-manager]' 'MISSING' (Get-TimeoutVerdict $mutPath 'roo-state-manager')
[System.IO.File]::Delete($mutPath)

Write-Host ("  info: shipped template untouched on disk (LastWriteTimeUtc {0:o})" -f (Get-Item $TemplatePath).LastWriteTimeUtc)

# ============================================================================
# Test 3: both relay entries declare transportType "streamable-http"
# (#1357 gap flagged in the issue state block: the live config carries the
# field on both relays, the template on neither -- a deploy from the template
# alone would silently fall back to the default transport.)
# ============================================================================
Write-Host "`n=== Test 3: relay transportType on the shipped template ===" -ForegroundColor Cyan

function Get-TransportVerdict {
    param([string]$Path, [string]$ServerName)
    if (-not (Test-Path $Path)) { return 'PARSE-ERROR' }
    $raw = [System.IO.File]::ReadAllText((Resolve-Path $Path))
    $obj = $null
    try { $obj = $raw | ConvertFrom-Json } catch { return 'PARSE-ERROR' }
    if ($null -eq $obj.mcpServers) { return 'PARSE-ERROR' }
    # An absent relay entry is not a parse failure -- it deserves its own
    # verdict instead of the misleading PARSE-ERROR (review of #4743).
    $entry = $obj.mcpServers.$ServerName
    if ($null -eq $entry) { return 'SERVER-MISSING' }
    $v = $entry.transportType
    if ($null -eq $v) { return 'MISSING' }
    if (-not ($v -is [string])) { return 'NOT-A-STRING' }
    # -cne, not -ne: PowerShell comparisons are case-INsensitive by default,
    # so 'STREAMABLE-HTTP' would sail through -ne (review of #4743).
    if ($v -cne 'streamable-http') { return 'WRONG-VALUE' }
    return 'OK'
}

foreach ($relay in @('sk-agent', 'roo-state-manager')) {
    Assert-Equal "shipped template transportType [$relay]" 'OK' (Get-TransportVerdict $TemplatePath $relay)
}

# ============================================================================
# Test 4: transport predicate mutation cases (same discipline as Test 2)
# ============================================================================
Write-Host "`n=== Test 4: transportType mutation cases ===" -ForegroundColor Cyan

$ttCanonical = @'
{
  "mcpServers": {
    "sk-agent": {
      "url": "http://host.docker.internal:8100/mcp",
      "transportType": "streamable-http"
    },
    "roo-state-manager": {
      "url": "http://host.docker.internal:9091/servers/roo-state-manager/mcp",
      "transportType": "streamable-http"
    }
  }
}
'@

# "field removed" mutant via re-serialization (no dangling comma -- same
# pattern as the timeout cases).
$ttNoField = $ttCanonical | ConvertFrom-Json
$ttNoField.mcpServers.'sk-agent'.PSObject.Properties.Remove('transportType')
$ttNoFieldDoc = $ttNoField | ConvertTo-Json -Depth 10

$ttCases = @(
    @{ Name = 'transportType missing (#1357 gap)';    Verdict = 'MISSING';      Doc = $ttNoFieldDoc },
    @{ Name = 'transportType "sse" (legacy)';         Verdict = 'WRONG-VALUE';  Doc = $ttCanonical.Replace('"streamable-http"', '"sse"') },
    @{ Name = 'transportType "stdio"';                Verdict = 'WRONG-VALUE';  Doc = $ttCanonical.Replace('"streamable-http"', '"stdio"') },
    @{ Name = 'transportType numeric';                Verdict = 'NOT-A-STRING'; Doc = $ttCanonical.Replace('"transportType": "streamable-http"', '"transportType": 1') },
    @{ Name = 'transportType "STREAMABLE-HTTP" (case)'; Verdict = 'WRONG-VALUE'; Doc = $ttCanonical.Replace('"streamable-http"', '"STREAMABLE-HTTP"') }
)

$ttMutPath = Join-Path $tmpDir 'mcp-proxy-template-transport.mutant.json'
foreach ($c in $ttCases) {
    [System.IO.File]::WriteAllText($ttMutPath, $c.Doc, [System.Text.UTF8Encoding]::new($false))
    Assert-Equal $c.Name $c.Verdict (Get-TransportVerdict $ttMutPath 'sk-agent')
}

# Review of #4743: Test 4 only ever mutated sk-agent, and a relay entry
# absent outright must read SERVER-MISSING, not the misleading PARSE-ERROR.
$ttNoServer = $ttCanonical | ConvertFrom-Json
$ttNoServer.mcpServers.PSObject.Properties.Remove('roo-state-manager')
$ttNoServerDoc = $ttNoServer | ConvertTo-Json -Depth 10

$ttNoFieldRsm = $ttCanonical | ConvertFrom-Json
$ttNoFieldRsm.mcpServers.'roo-state-manager'.PSObject.Properties.Remove('transportType')
$ttNoFieldRsmDoc = $ttNoFieldRsm | ConvertTo-Json -Depth 10

foreach ($pair in @(
    @{ Name = 'relay entry removed [roo-state-manager]';   Verdict = 'SERVER-MISSING'; Doc = $ttNoServerDoc },
    @{ Name = 'transportType missing [roo-state-manager]'; Verdict = 'MISSING';        Doc = $ttNoFieldRsmDoc }
)) {
    [System.IO.File]::WriteAllText($ttMutPath, $pair.Doc, [System.Text.UTF8Encoding]::new($false))
    Assert-Equal $pair.Name $pair.Verdict (Get-TransportVerdict $ttMutPath 'roo-state-manager')
}
[System.IO.File]::Delete($ttMutPath)

# ============================================================================
# Test 4b: the roo-state-manager hop uses the path the host proxy serves.
# Same discipline as above: one predicate, run on the shipped template, then
# on mutants of that template -- the first one is the defect itself.
# ============================================================================
Write-Host "`n=== Test 4b: path of the roo-state-manager hop ===" -ForegroundColor Cyan

function Get-HopPathVerdict {
    param([string]$Path, [string]$ServerName)
    if (-not (Test-Path $Path)) { return 'PARSE-ERROR' }
    $raw = [System.IO.File]::ReadAllText((Resolve-Path $Path))
    $obj = $null
    try { $obj = $raw | ConvertFrom-Json } catch { return 'PARSE-ERROR' }
    if ($null -eq $obj.mcpServers) { return 'PARSE-ERROR' }
    $entry = $obj.mcpServers.$ServerName
    if ($null -eq $entry) { return 'SERVER-MISSING' }
    $uri = $null
    if (-not [System.Uri]::TryCreate("$($entry.url)", [System.UriKind]::Absolute, [ref]$uri)) { return 'NOT-A-URL' }
    # -cne: a path is case-sensitive for the server, not for PowerShell -ne.
    if ($uri.AbsolutePath -cne "/servers/$ServerName/mcp") { return 'WRONG-PATH' }
    return 'OK'
}

Assert-Equal 'shipped template path [roo-state-manager]' 'OK' (Get-HopPathVerdict $TemplatePath 'roo-state-manager')

$hopCases = @(
    @{ Name = 'path without /servers/ (404 on the host proxy)'; Verdict = 'WRONG-PATH'; Url = 'http://host.docker.internal:9091/roo-state-manager/mcp' },
    @{ Name = 'path in another case';                           Verdict = 'WRONG-PATH'; Url = 'http://host.docker.internal:9091/Servers/roo-state-manager/mcp' },
    @{ Name = 'path of another server';                         Verdict = 'WRONG-PATH'; Url = 'http://host.docker.internal:9091/servers/sk-agent/mcp' },
    @{ Name = 'url emptied';                                    Verdict = 'NOT-A-URL';  Url = '' }
)
$hopMutPath = Join-Path $tmpDir 'mcp-proxy-template-hop-path.mutant.json'
foreach ($c in $hopCases) {
    $hopDoc = Get-Content $TemplatePath -Raw | ConvertFrom-Json
    $hopDoc.mcpServers.'roo-state-manager'.url = $c.Url
    [System.IO.File]::WriteAllText($hopMutPath, ($hopDoc | ConvertTo-Json -Depth 10), [System.Text.UTF8Encoding]::new($false))
    Assert-Equal $c.Name $c.Verdict (Get-HopPathVerdict $hopMutPath 'roo-state-manager')
}
[System.IO.File]::Delete($hopMutPath)

# ============================================================================
# Test 5: the base image is pinned, and the form follows the pinned version.
# The timeout form above is only correct for a v1.x base. A floating
# `:latest` is what let #5799 reach a rebuild, so the FROM line must carry a
# version AND a digest, and the version it pins decides the expected form.
# ============================================================================
Write-Host "`n=== Test 5: the relay Dockerfile pins its base (#5799) ===" -ForegroundColor Cyan

function Get-BaseVerdict {
    param([string]$Path)
    if (-not (Test-Path $Path)) { return 'NO-DOCKERFILE' }
    $from = $null
    foreach ($line in [System.IO.File]::ReadAllLines((Resolve-Path $Path))) {
        if ($line -match '^\s*FROM\s+(?<img>\S+)') { $from = $Matches['img']; break }
    }
    if ($null -eq $from) { return 'NO-FROM' }
    if ($from -notmatch '^ghcr\.io/tbxark/mcp-proxy:v(?<ver>\d+)\.(?<minor>\d+)\.(?<patch>\d+)@sha256:(?<digest>[0-9a-f]{64})$') {
        if ($from -match ':latest$') { return 'FLOATING-LATEST' }
        if ($from -match '@sha256:') { return 'NO-VERSION' }
        return 'NOT-PINNED'
    }
    return 'OK'
}

function Get-PinnedBaseMajor {
    param([string]$Path)
    foreach ($line in [System.IO.File]::ReadAllLines((Resolve-Path $Path))) {
        if ($line -match '^\s*FROM\s+ghcr\.io/tbxark/mcp-proxy:v(?<major>\d+)\.') { return [int]$Matches['major'] }
    }
    return $null
}

Assert-Equal 'relay Dockerfile pins its base (tag + digest)' 'OK' (Get-BaseVerdict $DockerfilePath)

$baseMajor = Get-PinnedBaseMajor $DockerfilePath
$expectedForm = 'STRING'
if ($null -ne $baseMajor -and $baseMajor -lt 1) { $expectedForm = 'NUMBER' }
Write-Host ("  info: pinned base major version = {0} -> expected timeout form = {1}" -f $baseMajor, $expectedForm)

# The two forms are exclusive, so the template's form is not a free choice:
# on a v1.x base the numeric form is refused at load, on a v0.x base the
# string form is. Assert the form the pinned base demands.
if ($expectedForm -eq 'STRING') {
    foreach ($relay in $RelayTimeoutServers) {
        $raw = Get-Content $TemplatePath -Raw | ConvertFrom-Json
        $v = $raw.mcpServers.$relay.timeout
        $isString = ($v -is [string])
        Assert-Equal ("timeout form on a v1.x base [$relay]") 'True' ("$isString")
    }
} else {
    foreach ($relay in $RelayTimeoutServers) {
        $raw = Get-Content $TemplatePath -Raw | ConvertFrom-Json
        $v = $raw.mcpServers.$relay.timeout
        $isNumber = ($v -is [long] -or $v -is [int] -or $v -is [double] -or $v -is [decimal])
        Assert-Equal ("timeout form on a v0.x base [$relay]") 'True' ("$isNumber")
    }
}

# Mutation cases for the pinning predicate: a floating tag and a tag without
# a digest are the two ways the base can drift again.
$dfMutPath = Join-Path $tmpDir 'mcp-proxy-dockerfile.mutant'
$dfCases = @(
    @{ Name = 'base pinned with a floating :latest'; Verdict = 'FLOATING-LATEST'; Doc = "FROM ghcr.io/tbxark/mcp-proxy:latest`n" },
    @{ Name = 'base with a tag but no digest';      Verdict = 'NOT-PINNED';      Doc = "FROM ghcr.io/tbxark/mcp-proxy:v1.8.0`n" },
    @{ Name = 'no FROM line';                       Verdict = 'NO-FROM';         Doc = "# nothing`n" }
)
foreach ($c in $dfCases) {
    [System.IO.File]::WriteAllText($dfMutPath, $c.Doc, [System.Text.UTF8Encoding]::new($false))
    Assert-Equal $c.Name $c.Verdict (Get-BaseVerdict $dfMutPath)
}
[System.IO.File]::Delete($dfMutPath)

# ============================================================================
Write-Host "`n=== Summary ===" -ForegroundColor Cyan
Write-Host "  Passed: $TestsPassed" -ForegroundColor Green
Write-Host "  Failed: $TestsFailed" -ForegroundColor $(if ($TestsFailed -gt 0) { 'Red' } else { 'Green' })
if ($TestsFailed -gt 0) { exit 1 }
Write-Host "ALL TESTS PASSED" -ForegroundColor Green
exit 0
