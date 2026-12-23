# Regression harness for save-tool-usage-snapshot.ps1 (#4884).
#
# Measured on ai-01, 30/11/2026: the weekly run timed out on its only save_snapshot call (300 s
# client cap) and the scheduled task still reported 0. The week had no snapshot and nothing said so.
# Replayed off-window at 11:29Z, the same task saved on its first call.
#
# Dynamic: runs the PRODUCTION script in a child process of the same engine, with a fake claude that
# fails its first N calls with the real timeout tool result, then answers with the real escaped
# "status": "saved" tool result. No real claude, no MCP, no schtask, logs in a temp dir.
# Runs under Windows PowerShell 5.1 and pwsh 7 (Windows and Linux).

$ErrorActionPreference = 'Stop'
$script:Fails = 0

function Assert-That([string]$Label, [bool]$Condition) {
    if ($Condition) { Write-Host "  OK   $Label" }
    else { $script:Fails++; Write-Host "  FAIL $Label" -ForegroundColor Red }
}

Write-Host "=== save-tool-usage-snapshot harness ==="
Write-Host "Engine: PowerShell $($PSVersionTable.PSVersion)"

$Target = [System.IO.Path]::GetFullPath([System.IO.Path]::Combine($PSScriptRoot, '..', '..', 'scheduling', 'save-tool-usage-snapshot.ps1'))
if (-not (Test-Path $Target)) { Write-Host "  FAIL script introuvable ($Target)" -ForegroundColor Red; exit 1 }
$Source = Get-Content $Target -Raw
$CodeLines = @(Get-Content $Target | Where-Object { $_ -notmatch '^\s*#' })

Assert-That "aucun chemin de depot code en dur hors commentaire (lecteur:\...)" (@($CodeLines | Where-Object { $_ -match '"[A-Za-z]:\\' }).Count -eq 0)
Assert-That "racine du depot derivee de PSScriptRoot" ($Source -match '\$RepoRoot = .*\$PSScriptRoot')

$Work = Join-Path ([System.IO.Path]::GetTempPath()) "snapshot-harness-$(Get-Random)"
New-Item -ItemType Directory -Path $Work -Force | Out-Null
$Fake = Join-Path $Work 'fake-claude.ps1'
$State = Join-Path $Work 'calls.txt'

# Single-quoted lines keep \" literal: this is the JSON-escaped form claude -p writes in stream-json.
$fakeBody = @'
$n = 0
if (Test-Path $env:FAKE_SNAPSHOT_STATE) { $n = [int](Get-Content $env:FAKE_SNAPSHOT_STATE -Raw) }
$n++
Set-Content -Path $env:FAKE_SNAPSHOT_STATE -Value $n
$fail = [int]$env:FAKE_SNAPSHOT_FAIL_FIRST
$partial = 0; if ($env:FAKE_SNAPSHOT_PARTIAL_COUNT) { $partial = [int]$env:FAKE_SNAPSHOT_PARTIAL_COUNT }
if ($n -le $fail) {
    '{"type":"user","message":{"content":[{"type":"tool_result","is_error":true,"content":"Tool \"roosync_indexing\" timed out after 300s"}]}}'
    '{"type":"result","subtype":"success","is_error":false,"result":"L operation a echoue : save_snapshot a expire apres 300 secondes."}'
} elseif ($n -le ($fail + $partial)) {
    '{"type":"user","message":{"content":[{"type":"tool_result","content":[{"type":"text","text":"{\n  \"action\": \"save_snapshot\",\n  \"status\": \"saved-partial\"\n}"}]}]}}'
} else {
    '{"type":"user","message":{"content":[{"type":"tool_result","content":[{"type":"text","text":"{\n  \"action\": \"save_snapshot\",\n  \"status\": \"saved\"\n}"}]}]}}'
}
'@
[System.IO.File]::WriteAllText($Fake, $fakeBody, (New-Object System.Text.UTF8Encoding($false)))

$Engine = (Get-Process -Id $PID).Path

function Invoke-Case([int]$FailFirst, [int]$MaxAttempts, [int]$PartialCount = 0) {
    if (Test-Path $State) { Remove-Item $State }
    $logDir = Join-Path $Work "logs-$FailFirst-$PartialCount-$MaxAttempts"
    $env:FAKE_SNAPSHOT_STATE = $State
    $env:FAKE_SNAPSHOT_FAIL_FIRST = "$FailFirst"
    $env:FAKE_SNAPSHOT_PARTIAL_COUNT = "$PartialCount"
    & $Engine -NoProfile -ExecutionPolicy Bypass -File $Target -MaxAttempts $MaxAttempts -RetryDelaySeconds 0 -ClaudeCommand $Fake -LogDir $logDir *> $null
    $code = $LASTEXITCODE
    $calls = 0; if (Test-Path $State) { $calls = [int](Get-Content $State -Raw) }
    $log = ''; $f = Get-ChildItem $logDir -Filter 'snapshot-*.log' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($f) { $log = Get-Content $f.FullName -Raw }
    return [pscustomobject]@{ Code = $code; Calls = $calls; Log = $log }
}

try {
    $r = Invoke-Case -FailFirst 0 -MaxAttempts 3
    Assert-That "succes au 1er appel : exit 0" ($r.Code -eq 0)
    Assert-That "succes au 1er appel : 1 seul appel" ($r.Calls -eq 1)

    $r = Invoke-Case -FailFirst 1 -MaxAttempts 3
    Assert-That "timeout puis succes : exit 0" ($r.Code -eq 0)
    Assert-That "timeout puis succes : 2 appels" ($r.Calls -eq 2)
    Assert-That "timeout puis succes : le journal nomme la tentative gagnante" ($r.Log -match 'Snapshot saved on attempt 2')

    $r = Invoke-Case -FailFirst 9 -MaxAttempts 3
    Assert-That "aucun succes : exit 1 (plus de 0 menteur)" ($r.Code -eq 1)
    Assert-That "aucun succes : exactement MaxAttempts appels" ($r.Calls -eq 3)
    Assert-That "aucun succes : le journal dit FAILED" ($r.Log -match 'Snapshot FAILED')

    # #2319 follow-up (review point 1): "saved-partial" is not "saved". The old pattern had no
    # closing quote and stopped the loop on it, reporting success.
    $r = Invoke-Case -FailFirst 0 -PartialCount 1 -MaxAttempts 3
    Assert-That "partiel puis succes : exit 0" ($r.Code -eq 0)
    Assert-That "partiel puis succes : 2 appels (le partiel n'arrete pas la boucle)" ($r.Calls -eq 2)
    Assert-That "partiel puis succes : le journal nomme la tentative gagnante" ($r.Log -match 'Snapshot saved on attempt 2')

    $r = Invoke-Case -FailFirst 0 -PartialCount 9 -MaxAttempts 2
    Assert-That "partiel seulement : exit 2 (pas 0 menteur)" ($r.Code -eq 2)
    Assert-That "partiel seulement : exactement MaxAttempts appels" ($r.Calls -eq 2)
    Assert-That "partiel seulement : le journal dit PARTIAL" ($r.Log -match 'Snapshot PARTIAL')
    Assert-That "partiel seulement : aucune ligne de succes" (-not ($r.Log -match 'Snapshot saved on attempt'))
} finally {
    Remove-Item Env:FAKE_SNAPSHOT_STATE -ErrorAction SilentlyContinue
    Remove-Item Env:FAKE_SNAPSHOT_FAIL_FIRST -ErrorAction SilentlyContinue
    Remove-Item Env:FAKE_SNAPSHOT_PARTIAL_COUNT -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $Work -Recurse -Force -ErrorAction SilentlyContinue
}

if ($script:Fails -gt 0) { Write-Host "FAILED: $script:Fails assertion(s)" -ForegroundColor Red; exit 1 }
Write-Host "PASSED"
exit 0
