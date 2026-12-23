<#
.SYNOPSIS
    Static harness for the PR negation auto-close guard (#3626).
.DESCRIPTION
    GitHub's auto-close parser is token-based: it matches a closing keyword
    (close, closes, closed, fix, fixes, fixed, resolve, resolves, resolved)
    followed by '#N'. A negation keyword adjacent to that pairing does NOT
    disarm the auto-close -- per the official docs (verbatim):

      "A negation keyword is not supported for closing issues. The keyword
       'not' cannot be used ... to negate a closing keyword. For example,
       'Closes NOT #...' will still close the issue."

    This harness exercises the same logic that the workflow at
    .github/workflows/pr-negation-autoclose.yml applies: scan a window of 200
    chars around each `#NNNN` for the co-occurrence of a negation pattern and
    a closing keyword. If both are present, the pair is flagged.

    It also mirrors the workflow's override-marker semantics: the marker
    [NEGATION-AUTOCLOSE-OK] disarms the guard ONLY when it sits alone on its
    own line of the body (code spans stripped first). An inline citation --
    which is what any body documenting the escape hatch produces -- must NOT
    disarm it.

    The workflow sources these patterns inline (so a PR cannot drift the
    patterns away from what CI runs); this harness mirrors that source so a
    change here forces a re-evaluation of the test cases. A test that cannot
    fail proves nothing: every "does not flag" case below passes a non-empty
    closing-refs list so the reference loop actually runs (an empty list
    short-circuits to a no-op -- the vacuous-test defect an earlier cut of
    this file shipped with).

    Finally, the harness compiles the workflow's embedded github-script block
    with node (AsyncFunction -- the same constructor actions/github-script
    uses). The workflow's first cut shipped a SyntaxError nobody caught
    because nothing compiled the block; this guard is red on that class.

    Placed in scripts/testing/harness/ alongside the other static guards
    (test-listener-issue-refs.ps1, test-schtask-result-filter.ps1, ...). Wired
    into the scheduling-harness job so a change landing on main re-runs it.
#>

$ErrorActionPreference = 'Stop'

# Mirror the patterns in .github/workflows/pr-negation-autoclose.yml.
# If you change one, change the other.
$negationPatterns = @(
    # #5512: a hyphenated identifier NOT-REQUIRED / NOT-FOUND / NOT-APPLICABLE
    # is not a negation (there is a word boundary between T and '-').
    '\bnot\b(?!-\w)',
    '\bno\s+longer\b',
    '\bdoes\s+not\b',
    '\bdo\s+not\b',
    "\bdoesn['\u2019]?t\b",
    "\bdon['\u2019]?t\b",
    '\bstays?\s+open\b',
    '\bremains?\s+open\b',
    '\b(study|draft|proposal|investigation)\s+is\s+the\s+deliverable\b',
    # #5527: forms of negation carrying no standalone 'not' token (isn't,
    # won't, cannot, can't; ASCII ' or U+2019) or needing a closing keyword
    # after 'never'. Bare 'never' stays out: 5 corpus windows would newly
    # arm (all affirmative uses; sweep of 500 PRs, measured 20/12).
    # Review 6433499797: resolv(?:e[sd])? missed bare 'resolve' --
    # 'resolve[sd]?' pins all three forms.
    "\bisn['\u2019]?t\b",
    "\bwon['\u2019]?t\b",
    '\bwill\s+not\b',
    "\bcan(?:not|['\u2019]t)\b",
    '\bnever\s+(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b'
)
$closingKeywords = @(
    '\bclose[sd]?\b',
    '\bfix(?:e[sd])?\b',
    '\bresolve[sd]?\b'
)

# === Reference pattern: #NNNN, 4-digit floor (both live repos number in 4+).
$refRe = '#(\d{4,})\b'

$TestsPassed = 0
$TestsFailed = 0

function Assert-Equal {
    param([string]$TestName, $Expected, $Actual)
    if ($Expected -eq $Actual) {
        Write-Host "  PASS: $TestName (expected=$Expected, got=$Actual)" -ForegroundColor Green
        $script:TestsPassed++
    } else {
        Write-Host "  FAIL: $TestName (expected=$Expected, got=$Actual)" -ForegroundColor Red
        $script:TestsFailed++
    }
}

# Strip fenced code blocks and inline code (the GitHub parser also ignores
# those). Mirrors the workflow logic so the test is in lockstep.
function Remove-CodeSpans([string]$s) {
    $s = [regex]::Replace($s, '```[\s\S]*?```', '')
    $s = [regex]::Replace($s, '`[^`\n]*`', '')
    return $s
}

function Test-ArmingNegation {
    param([string]$Body, [int[]]$ClosingRefs, [string[]]$Patterns)
    # #5527: -Patterns lets a test withhold one pattern (the mutant form the
    # issue asks for: a withheld pattern must stop its phrase from arming).
    if (-not $PSBoundParameters.ContainsKey('Patterns')) { $Patterns = $negationPatterns }
    $hits = @()
    foreach ($m in [regex]::Matches($Body, $refRe)) {
        $n = [int]$m.Groups[1].Value
        if (-not $ClosingRefs -or ($ClosingRefs -notcontains $n)) { continue }
        $start = [Math]::Max(0, $m.Index - 200)
        $end   = [Math]::Min($Body.Length, $m.Index + $m.Length + 200)
        $window = Remove-CodeSpans $Body.Substring($start, $end - $start)
        $hasNeg  = $false
        foreach ($p in $Patterns) { if ($window -match $p) { $hasNeg  = $true; break } }
        $hasClos = $false
        foreach ($p in $closingKeywords) { if ($window -match $p) { $hasClos = $true; break } }
        if ($hasNeg -and $hasClos) { $hits += $n }
    }
    return $hits
}

# Mirror of the workflow's override-marker check: the marker counts ONLY when
# alone on its own line, after code spans are stripped. An inline citation
# (prose or code) must return $false -- the self-bypass regression this
# guard exists for.
function Test-MarkerOverride {
    param([string]$Body)
    $s = Remove-CodeSpans $Body
    return [regex]::IsMatch($s, '(?m)^\s*\[NEGATION-AUTOCLOSE-OK\]\s*$')
}

# ============================================================================
# Test 1: the original defect -- "Does not close #NNNN" arms auto-close.
# Pre-fix behavior: GitHub would close #3276 at merge.
# ============================================================================
Write-Host "=== Test 1: negation prose ARMS the auto-close ===" -ForegroundColor Cyan

$body1 = @'
## Summary

Some fix here.

## Scope

Instrumentation only. Does not close #3276 - the runtime root cause stays open; this is a robustness fix in the detector that exists to measure it.

Refs #3276
'@
$hits1 = Test-ArmingNegation $body1 @(3276)
Assert-Equal 'negation prose arms the auto-close (3276 in hits)' $true ($hits1 -contains 3276)

# ============================================================================
# Test 2: the previous production precedent (#3232 / #3156).
# ============================================================================
Write-Host "`n=== Test 2: 'Does NOT close' (study deliverable phrasing) ===" -ForegroundColor Cyan

$body2 = 'Does NOT close #3156 - the study is the deliverable; implementation decision remains with the user.'
Assert-Equal 'study-deliverable phrasing arms #3156' '3156' ((Test-ArmingNegation $body2 @(3156)) -join ',')

# ============================================================================
# Test 3: a clean Closes (no negation) does NOT arm -- it is the intended use.
# ============================================================================
Write-Host "`n=== Test 3: intended Closes is not a false positive ===" -ForegroundColor Cyan

$body3 = @'
## Summary
Real fix.
Closes #3626
'@
Assert-Equal 'intended Closes does not flag' '' ((Test-ArmingNegation $body3 @(3626)) -join ',')

# ============================================================================
# Test 4: Refs alone does not arm.
# ============================================================================
Write-Host "`n=== Test 4: Refs without Closes does not arm ===" -ForegroundColor Cyan

$body4 = 'Instrumentation only. Refs #3276.'
Assert-Equal 'Refs alone does not flag' '' ((Test-ArmingNegation $body4 @(3276)) -join ',')

# ============================================================================
# Test 5: negation keyword without closing keyword does not arm.
# ============================================================================
Write-Host "`n=== Test 5: negation without closing keyword does not arm ===" -ForegroundColor Cyan

$body5 = 'We did not touch #3276 in this change.'
Assert-Equal 'negation without closing keyword does not flag' '' ((Test-ArmingNegation $body5 @(3276)) -join ',')

# ============================================================================
# Test 6: closing keyword without negation does not arm (counter-direction).
# The closing-refs list MUST be non-empty: with @() the guard
# `if (-not $ClosingRefs ...) { continue }` skips every reference and the
# assertion passes against a no-op (the vacuous form this test shipped with).
# ============================================================================
Write-Host "`n=== Test 6: closing keyword without negation does not arm ===" -ForegroundColor Cyan

$body6 = 'Fixes #3276 in a companion PR, intended closure.'
Assert-Equal 'closing keyword without negation does not flag' '' ((Test-ArmingNegation $body6 @(3276)) -join ',')

# ============================================================================
# Test 7: code spans are excluded (the GitHub parser also ignores them).
# A negation inside a code block must not arm.
# ============================================================================
Write-Host "`n=== Test 7: negation inside code spans is excluded ===" -ForegroundColor Cyan

$body7 = @'
Documentation note: `Does not close #3276` -- pattern reference only.
'@
Assert-Equal 'inline code span excludes negation' '' ((Test-ArmingNegation $body7 @(3276)) -join ',')

$body7b = @'
```text
Does not close #3276
```
'@
Assert-Equal 'fenced code block excludes negation' '' ((Test-ArmingNegation $body7b @(3276)) -join ',')

# ============================================================================
# Test 8: window boundary. Negation > 200 chars away must not arm.
# The actual defect places the negation on the same line, but the window has
# to be wide enough to catch typical author prose.
# ============================================================================
Write-Host "`n=== Test 8: window boundary ===" -ForegroundColor Cyan

# Negation 250 chars before the ref. With a 200-char window it MUST NOT match.
$pad = 'x' * 250
$body8 = "Does not close. $pad #3276"
Assert-Equal 'negation beyond window does not arm' '' ((Test-ArmingNegation $body8 @(3276)) -join ',')

# Negation 50 chars before the ref. With a 200-char window it MUST match.
$body8b = "Does not close. $($pad.Substring(0,150)) #3276"
Assert-Equal 'negation within window arms' '3276' ((Test-ArmingNegation $body8b @(3276)) -join ',')

# ============================================================================
# Test 9: the override marker (escape hatch). Two halves:
#   9a. The marker does not change the arming decision in Test-ArmingNegation
#       (the workflow short-circuits before that function).
#   9b. The override semantics themselves: the marker disarms ONLY when alone
#       on its own line. An inline citation -- prose or code, exactly what a
#       body documenting the escape hatch produces -- must NOT disarm. This
#       is the self-bypass regression: the guard's introducing PR cited the
#       marker three times inline while a raw substring check would have
#       swallowed all three.
# ============================================================================
Write-Host "`n=== Test 9: override marker is recognized ===" -ForegroundColor Cyan

# 9a: a body containing the marker would still arm if the marker were removed.
$body9 = "[NEGATION-AUTOCLOSE-OK]`nDoes not close #3276."
Assert-Equal 'body with marker still arms pre-shortcut' '3276' ((Test-ArmingNegation $body9 @(3276)) -join ',')

# 9b: the override discriminator. Here-strings (single-quoted) keep the
# backticks literal -- in a double-quoted PS string they are escape chars and
# would silently vanish from the fixture.
$body9b = @'
Some prose.
[NEGATION-AUTOCLOSE-OK]
Does not close #3276.
'@
Assert-Equal 'marker alone on its own line overrides' $true (Test-MarkerOverride $body9b)

$body9c = @'
The marker [NEGATION-AUTOCLOSE-OK] cited inline mid-sentence, as prose documentation does.
'@
Assert-Equal 'marker cited inline in prose does NOT override' $false (Test-MarkerOverride $body9c)

$body9d = @'
The override marker `[NEGATION-AUTOCLOSE-OK]` is documented inside code spans.
'@
Assert-Equal 'marker inside an inline code span does NOT override' $false (Test-MarkerOverride $body9d)

$body9e = @'
Example fence:
```
[NEGATION-AUTOCLOSE-OK]
```
End.
'@
Assert-Equal 'marker alone inside a fenced block does NOT override' $false (Test-MarkerOverride $body9e)

# ============================================================================
# Test 10: the mutation bit. A keyword-only pass would NOT distinguish
# arming-with-negation from intended-closes. So we assert the discriminator
# is actually discriminating.
# ============================================================================
Write-Host "`n=== Test 10: discrimination (arming vs intended) ===" -ForegroundColor Cyan

$intended  = 'Closes #3626'
$arming    = 'Does not close #3626'

# Test-ArmingNegation takes a closing-refs list. For the intended case the
# ref IS closing; for the arming case the ref IS closing too (GitHub has
# already pre-resolved both). The discriminator is the negation.
Assert-Equal 'intended does not arm'   ''           ((Test-ArmingNegation $intended  @(3626)) -join ',')
Assert-Equal 'arming-with-negation arms' '3626'    ((Test-ArmingNegation $arming    @(3626)) -join ',')

# ============================================================================
# Test 11: compile guard. Extract the github-script block from the workflow
# YAML and compile it with node's AsyncFunction -- the same constructor
# actions/github-script uses. The workflow's first cut shipped a quoting
# SyntaxError that CI never saw because nothing compiled the block; this
# guard is red on that whole defect class.
# ============================================================================
Write-Host "`n=== Test 11: workflow script block compiles (AsyncFunction) ===" -ForegroundColor Cyan

$repoRoot = (Get-Item $PSScriptRoot).Parent.Parent.Parent.FullName
$wfPath = Join-Path $repoRoot '.github/workflows/pr-negation-autoclose.yml'

$wfLines = Get-Content $wfPath
$scriptIdx = -1
for ($i = 0; $i -lt $wfLines.Count; $i++) {
    if ($wfLines[$i] -match '^\s*script:\s*\|\s*$') { $scriptIdx = $i; break }
}
if ($scriptIdx -lt 0) {
    Write-Host "  FAIL: no 'script: |' block found in $wfPath" -ForegroundColor Red
    $TestsFailed++
} elseif (-not (Get-Command node -ErrorAction SilentlyContinue)) {
    Write-Host "  FAIL: node not found on PATH -- cannot compile-check the workflow script" -ForegroundColor Red
    $TestsFailed++
} else {
    $keyIndent = $wfLines[$scriptIdx].Length - $wfLines[$scriptIdx].TrimStart(' ').Length
    $block = New-Object System.Collections.Generic.List[string]
    for ($i = $scriptIdx + 1; $i -lt $wfLines.Count; $i++) {
        $line = $wfLines[$i]
        if ($line.Trim() -eq '') { $block.Add(''); continue }
        if ($line -notmatch ('^\s{' + ($keyIndent + 1) + '}')) { break }
        $block.Add($line)
    }
    $n = 0
    foreach ($l in $block) { if ($l.Trim() -ne '') { $n = $l.Length - $l.TrimStart(' ').Length; break } }
    $js = ($block | ForEach-Object { $_.Substring([Math]::Min($n, $_.Length)) }) -join "`n"

    # Both the checker and the payload go through temp FILES: PowerShell 5.1
    # mangles embedded double quotes when passing -e payloads to native node
    # (measured: require("fs") arrived as require(fs)), and a path argument
    # survives unchanged on every shell.
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    $tmpJs = [System.IO.Path]::GetTempFileName()
    $tmpCheck = [System.IO.Path]::GetTempFileName() + '.js'
    [System.IO.File]::WriteAllText($tmpJs, $js, $utf8)
    [System.IO.File]::WriteAllText($tmpCheck,
        "const fs = require('fs');`n" +
        "const s = fs.readFileSync(process.argv[2], 'utf8');`n" +
        "const AF = Object.getPrototypeOf(async function(){}).constructor;`n" +
        "new AF(s);`n" +
        "console.log('COMPILES_OK');`n", $utf8)
    $null = & node $tmpCheck $tmpJs
    Assert-Equal 'workflow github-script block compiles (AsyncFunction)' 0 $LASTEXITCODE
    Remove-Item $tmpJs, $tmpCheck -ErrorAction SilentlyContinue
}

# ============================================================================
# Test 12: the permissions mapping regression (#3636). createComment on a PR
# posts to /issues/N/comments, but the resource behind a PR number is a pull
# request and the server authorizes against pull_requests, not issues. The
# original cut granted issues: write + pull-requests: read: every guidance
# comment died with 403 "Resource not accessible by integration" while the
# runner's setup log displayed "Issues: write" (run 34795588618, reproduced
# on PR #3637). Assert the workflow grants pull-requests: write.
# ============================================================================
Write-Host "`n=== Test 12: permissions grant pull-requests: write (#3636) ===" -ForegroundColor Cyan

$permGrantOk = $false
$inPermissions = $false
foreach ($l in (Get-Content $wfPath)) {
    if ($l -match '^permissions:\s*$') { $inPermissions = $true; continue }
    if ($inPermissions -and $l -match '^[^\s#]') { break }   # next top-level key
    if ($inPermissions -and $l -match '^\s+pull-requests:\s*write') { $permGrantOk = $true; break }
}
Assert-Equal 'workflow grants pull-requests: write' $true $permGrantOk

# ============================================================================
# Test 13: createComment is guarded (#3636). The guidance comment is the
# guard's main path in its nominal usage scenario; an unhandled HttpError
# there kills the run BEFORE core.setFailed, so the author gets a bare 403
# stack trace instead of the remediation. Assert the call sits inside a
# try/catch (raw-text check -- Test 11 already proves the block compiles).
# ============================================================================
Write-Host "`n=== Test 13: createComment wrapped in try/catch (#3636) ===" -ForegroundColor Cyan

$wfRaw = Get-Content $wfPath -Raw
Assert-Equal 'createComment preceded by try and followed by catch' $true `
    ([bool]($wfRaw -match '(?s)try\s*\{[\s\S]{0,2000}createComment[\s\S]{0,2000}\}\s*catch'))

# ============================================================================
# Test 14: hyphenated NOT-xxx identifiers are not negations (#5512).
# A status named NOT-REQUIRED (NOT-FOUND, NOT-APPLICABLE...) starts with 'NOT'
# followed by a hyphen: \bnot\b sees a word boundary between T and '-' and read
# the status as a negation. Measured on rx#5508: a mutation table row
# 'Apply decision to NOT-REQUIRED | 1 |' sat within 200 chars of the intended
# 'Closes #5507' and the guard failed. The pattern excludes a hyphen followed
# by a word character: \bnot\b(?!-\w) -- while a real negation in the same
# window still arms.
# ============================================================================
Write-Host "`n=== Test 14: hyphenated NOT-xxx identifiers are not negations (#5512) ===" -ForegroundColor Cyan

$body14 = @'
## Summary

| Mutation | Result |
|---|---|
| Apply decision to NOT-REQUIRED | 1 |
| Apply decision to NOT-APPLICABLE | 0 |

Closes #5507
'@
Assert-Equal 'NOT-REQUIRED near an intended Closes does not arm' '' ((Test-ArmingNegation $body14 @(5507)) -join ',')

$body14b = 'Apply decision to NOT-REQUIRED.' + ('x' * 10) + ' Closes #5507'
Assert-Equal 'NOT-REQUIRED on the same line as Closes does not arm' '' ((Test-ArmingNegation $body14b @(5507)) -join ',')

$body14c = 'NOT-FOUND does not close #5507 - stays open.'
Assert-Equal 'a hyphenated status does not mask a real negation in the same window' '5507' ((Test-ArmingNegation $body14c @(5507)) -join ',')

# ============================================================================
# Test 15: the negation forms that carry no standalone 'not' token (#5527).
# The four table phrases of the issue, plus the 'will not' and "can't"
# variants. Control: bare 'never' in an affirmative sentence stays out --
# 3 corpus windows would newly arm with bare never (all affirmative uses,
# measured 19/12).
# ============================================================================
Write-Host "`n=== Test 15: contractions and 'never <closing keyword>' arm (#5527) ===" -ForegroundColor Cyan

$body15a = "This PR only adds logging. The cause isn't fixed #5507 by this change."
Assert-Equal "isn't fixed arms #5507" '5507' ((Test-ArmingNegation $body15a @(5507)) -join ',')

$body15b = "Logging only. This won't fix #5507."
Assert-Equal "won't fix arms #5507" '5507' ((Test-ArmingNegation $body15b @(5507)) -join ',')

$body15c = "Without the kernel option the notebook cannot be fixed #5507."
Assert-Equal 'cannot be fixed arms #5507' '5507' ((Test-ArmingNegation $body15c @(5507)) -join ',')

$body15d = "Instrumentation only. It never resolves #5507."
Assert-Equal 'never resolves arms #5507' '5507' ((Test-ArmingNegation $body15d @(5507)) -join ',')

$body15e = "Logging only. This will not fix #5507."
Assert-Equal 'will not fix arms #5507' '5507' ((Test-ArmingNegation $body15e @(5507)) -join ',')

$body15f = "It can't fix #5507 on its own."
Assert-Equal "can't fix arms #5507" '5507' ((Test-ArmingNegation $body15f @(5507)) -join ',')

$body15g = 'The job was never paid twice. Closes #5507'
Assert-Equal 'bare never (affirmative) does not arm' '' ((Test-ArmingNegation $body15g @(5507)) -join ',')

# Review 6433499797 point 1: resolv(?:e[sd])? did not match bare 'resolve'
# (no word boundary after 'resolv' when 'e' is not followed by s/d).
# 'resolve[sd]?' pins resolve / resolves / resolved.
$body15h = "Instrumentation only. This doesn't resolve #5507."
Assert-Equal "doesn't resolve arms #5507" '5507' ((Test-ArmingNegation $body15h @(5507)) -join ',')

$body15i = "Instrumentation only. It never resolve #5507."
Assert-Equal 'never resolve arms #5507' '5507' ((Test-ArmingNegation $body15i @(5507)) -join ',')

$neverPin = '\bnever\s+(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b'
foreach ($form in @('resolve', 'resolves', 'resolved')) {
    Assert-Equal ("closing keyword matches '{0}'" -f $form) $true ([regex]::IsMatch("We $form it", $closingKeywords[2]))
    Assert-Equal ("never pattern matches 'never {0}'" -f $form) $true ([regex]::IsMatch("never $form", $neverPin))
}

# Review 6433499797 point 2: contractions typed with the typographic
# apostrophe U+2019 must arm as well as the ASCII form.
$ap = [char]0x2019
$body15j = "This PR only adds logging. The cause isn$($ap)t fixed #5507 by this change."
Assert-Equal "isn${ap}t (U+2019) fixed arms #5507" '5507' ((Test-ArmingNegation $body15j @(5507)) -join ',')
$body15k = "Logging only. This won$($ap)t fix #5507."
Assert-Equal "won${ap}t (U+2019) fix arms #5507" '5507' ((Test-ArmingNegation $body15k @(5507)) -join ',')
$body15l = "It can$($ap)t fix #5507 on its own."
Assert-Equal "can${ap}t (U+2019) fix arms #5507" '5507' ((Test-ArmingNegation $body15l @(5507)) -join ',')
$body15m = "This doesn$($ap)t close #5507."
Assert-Equal "doesn${ap}t (U+2019) close arms #5507" '5507' ((Test-ArmingNegation $body15m @(5507)) -join ',')
$body15n = "We don$($ap)t fix #5507 in this change."
Assert-Equal "don${ap}t (U+2019) fix arms #5507" '5507' ((Test-ArmingNegation $body15n @(5507)) -join ',')

# ============================================================================
# Test 16: each added #5527 pattern is pinned by an assertion that arms only
# through it -- withholding the pattern from the list must stop its phrase
# from arming (the mutant the issue's acceptance criteria describes). The
# workflow's negationPatterns array must also equal this harness's list,
# element for element, so dropping a pattern on either side turns red.
# ============================================================================
Write-Host "`n=== Test 16: each added pattern is individually pinned (#5527) ===" -ForegroundColor Cyan

$pins = @(
    @{ Name = "isn't";                   Pattern = "\bisn['\u2019]?t\b";                          Body = $body15a },
    @{ Name = "isn't (U+2019)";          Pattern = "\bisn['\u2019]?t\b";                          Body = $body15j },
    @{ Name = "won't";                   Pattern = "\bwon['\u2019]?t\b";                          Body = $body15b },
    @{ Name = 'cannot / can''t';         Pattern = "\bcan(?:not|['\u2019]t)\b";                   Body = $body15c },
    @{ Name = 'never + closing keyword'; Pattern = $neverPin;                                    Body = $body15d }
)
foreach ($pin in $pins) {
    $kept = @($negationPatterns | Where-Object { $_ -ne $pin.Pattern })
    $without = (Test-ArmingNegation -Body $pin.Body -ClosingRefs @(5507) -Patterns $kept) -join ','
    Assert-Equal ("withholding the {0} pattern stops the phrase arming" -f $pin.Name) '' $without
}

# List parity, workflow <-> harness (the mirror header says: change one, change
# the other). \bwill\s+not\b is subsumed by \bnot\b(?!-\w) for every phrase
# tried (kept per the issue's list; its own pin is this parity check).
$wfRaw16 = Get-Content $wfPath -Raw
$mBlock16 = [regex]::Match($wfRaw16, '(?s)const negationPatterns\s*=\s*\[(.*?)\];')
$jsPatterns = @()
if ($mBlock16.Success) {
    foreach ($line in ($mBlock16.Groups[1].Value -split "`r?`n")) {
        $t = $line.Trim()
        if ($t -eq '' -or $t.StartsWith('//')) { continue }
        $mm = [regex]::Match($t, '^/(.+)/([a-z]*)\s*,?\s*$')
        if ($mm.Success) { $jsPatterns += $mm.Groups[1].Value }
    }
}
Assert-Equal 'workflow negationPatterns block found' $true $mBlock16.Success
Assert-Equal 'workflow and harness pattern lists have the same length' $negationPatterns.Count $jsPatterns.Count
for ($i = 0; $i -lt [Math]::Min($negationPatterns.Count, $jsPatterns.Count); $i++) {
    Assert-Equal ("pattern $i identical in workflow and harness") $negationPatterns[$i] $jsPatterns[$i]
}

# ============================================================================
Write-Host "`n=== Summary ===" -ForegroundColor Cyan
Write-Host "  Passed: $TestsPassed" -ForegroundColor Green
Write-Host "  Failed: $TestsFailed" -ForegroundColor $(if ($TestsFailed -gt 0) { 'Red' } else { 'Green' })
if ($TestsFailed -gt 0) { exit 1 }
Write-Host "ALL TESTS PASSED" -ForegroundColor Green
exit 0
