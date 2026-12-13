#Requires -Version 5.1

<#
.SYNOPSIS
    Validate roo-state-manager build + tests before pushing

.DESCRIPTION
    GUARDRAIL: This script MUST be run before pushing changes to the
    roo-state-manager submodule. It ensures:
    1. TypeScript builds without errors
    2. CI-compatible tests pass (vitest.config.ci.ts)

    If this script fails, DO NOT PUSH.

    This prevents CI breakage that has occurred multiple times
    (issues #626, #636, jest.setup.js mock removal incident).

.PARAMETER Quick
    Run only the build check, skip tests (for documentation-only changes)

.PARAMETER SimulateVitestLog
    Test hook (#5103): parse this captured vitest output file instead of
    running build + tests. Used by the Pester witness to assert the verdict
    end-to-end; never set on a real validation run.

.PARAMETER SimulateVitestExit
    Test hook (#5103): reproduced exit code of the captured vitest run
    (default 0). Only meaningful with -SimulateVitestLog.

.EXAMPLE
    .\validate-before-push.ps1
    Full validation (build + CI tests)

.EXAMPLE
    .\validate-before-push.ps1 -Quick
    Quick validation (build only)
#>

param(
    [switch]$Quick,
    [string]$SimulateVitestLog,
    [int]$SimulateVitestExit = 0
)

$ErrorActionPreference = "Stop"

function ConvertTo-PlainText {
    param([object[]]$Output)
    # ANSI color codes: strip before any parsing (#5103). vitest 3.2.4
    # colorizes even under `cmd /c ... 2>&1`; the colored Tests summary line
    # is not matchable raw, and an unanchored case-insensitive scan used to
    # land on the Duration line (lowercase "tests 8ms") instead.
    return (($Output | Out-String) -replace "\x1b\[[0-9;]*m", "")
}

function Test-VitestUnhandledErrors {
    param([string]$PlainText)
    # vitest reports exceptions that escaped the tests outside the Tests line:
    # an "Unhandled Errors" block and/or an "Errors  N error(s)" summary row.
    # Measured 13/12 (ai-01 worker, #5103): a dying PostgreSQL backend escaped
    # the suite and could have killed the server; the "benign IPC noise"
    # branch had swallowed it. These are genuine failures, never noise.
    if ($PlainText -match "(?m)^\s*Errors\s+\d+\s+errors?\s*$") { return $true }
    return [bool]($PlainText -match "Unhandled Errors")
}

function Get-VitestVerdict {
    param(
        [object[]]$Output,
        [int]$ExitCode
    )
    $plain = ConvertTo-PlainText -Output $Output

    # The Tests summary line ("Tests  N passed [| M failed] ...") is the
    # authority. Anchored, on ANSI-stripped text (#5103): the raw colored line
    # never matched, and the last unanchored match was the Duration line.
    $testsLine = ($plain -split "\r?\n") |
        Select-String "^\s*Tests\s+\d+\s+(?:passed|failed)" |
        Select-Object -Last 1
    if (-not $testsLine) {
        # No summary line at all: vitest crashed or failed during collection - block.
        Write-Host "  FAIL: no test result line found (vitest exit $ExitCode)." -ForegroundColor Red
        Write-Host "  Likely a crash or collect error - investigate before pushing." -ForegroundColor Red
        Write-Host ""
        $Output | Select-Object -Last 30 | ForEach-Object { Write-Host "  $_" -ForegroundColor Red }
        return 1
    }
    # A green line has no "failed" token (vitest omits it at 0 failures) -> 0.
    $failed = if ($testsLine.Line -match "(\d+)\s+failed") { [int]$Matches[1] } else { 0 }

    if ($failed -gt 0) {
        Write-Host "  FAIL: $failed test(s) failed - DO NOT PUSH." -ForegroundColor Red
        Write-Host "  Fix failing tests first." -ForegroundColor Red
        Write-Host ""
        ($plain -split "\r?\n") | Select-String "Test Files|^\s*Tests " | ForEach-Object { Write-Host "  $_" -ForegroundColor Red }
        return 1
    }

    # "Test Files  N failed" is the most stable red signal (#5103): block on it
    # even when the Tests line parses green or is missing a failed token.
    if ($plain -match "(?m)^\s*Test Files\s+\d+\s+failed") {
        Write-Host "  FAIL: Test Files reports failed file(s) - DO NOT PUSH." -ForegroundColor Red
        Write-Host "  Fix failing tests first." -ForegroundColor Red
        Write-Host ""
        ($plain -split "\r?\n") | Select-String "Test Files|^\s*Tests " | ForEach-Object { Write-Host "  $_" -ForegroundColor Red }
        return 1
    }

    if (Test-VitestUnhandledErrors -PlainText $plain) {
        Write-Host "  FAIL: vitest reports unhandled error(s) - DO NOT PUSH." -ForegroundColor Red
        Write-Host "  An exception escaped the tests; this is not IPC teardown noise." -ForegroundColor Red
        Write-Host ""
        $Output | Select-Object -Last 30 | ForEach-Object { Write-Host "  $_" -ForegroundColor Red }
        return 1
    }

    # failed == 0 and no unhandled error: green tree. Show the summary.
    ($plain -split "\r?\n") | Select-String "Test Files|^\s*Tests " | ForEach-Object { Write-Host "  $_" -ForegroundColor Green }

    if ($ExitCode -ne 0) {
        # Green tree but non-zero exit: benign IPC teardown noise (the onTaskUpdate
        # timeout), NOT a test failure. Warn but do not block.
        Write-Host "  PASS (0 failed); vitest exit $ExitCode = benign IPC teardown noise, not a test failure." -ForegroundColor Yellow
    }
    return 0
}

# --- Entree CLI (saute quand dot-source par les tests : InvocationName = '.') ---
if ($MyInvocation.InvocationName -ne '.') {
    if ($SimulateVitestLog) {
        # Pester witness path (#5103): no build, no vitest run. Kept ahead of
        # every Windows-only path so the witness also runs on the Linux CI
        # runner (ubuntu-latest, unit-pester job).
        $simulated = @(Get-Content -LiteralPath $SimulateVitestLog -Encoding UTF8)
        exit (Get-VitestVerdict -Output $simulated -ExitCode $SimulateVitestExit)
    }

    $repoRoot = (Get-Item "$PSScriptRoot\..\..").FullName
    $mcpDir = Join-Path $repoRoot "mcps\internal\servers\roo-state-manager"

    Write-Host "=== Pre-Push Validation ===" -ForegroundColor Cyan
    Write-Host "Directory: $mcpDir"
    Write-Host ""

    Push-Location $mcpDir
    try {
        # Step 1: Build
        Write-Host "[1/2] Building TypeScript..." -ForegroundColor Yellow
        # cmd-layer stderr merge (#3731 class): PS 5.1 `2>&1` on a native + EAP=Stop
        # turns stderr warnings into a terminating NativeCommandError
        & cmd /c "npm run build 2>&1" | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Host "  FAIL: TypeScript build failed!" -ForegroundColor Red
            Write-Host "  DO NOT PUSH. Fix build errors first." -ForegroundColor Red
            exit 1
        }
        # #3713 W2: npm run build now publishes an immutable build-<sha16>/ vintage
        # behind the build-current marker (tsc emits to build-out/ scratch). The
        # artifact check must verify the PUBLISHED vintage; the legacy build/index.js
        # stays valid only on checkouts that predate the vintage pipeline — on a
        # fresh clone it never exists and this check would fail a green build.
        $indexJs = $null
        $markerFile = Join-Path $mcpDir "build-current"
        if (Test-Path $markerFile) {
            $vintage = (Get-Content -Raw -LiteralPath $markerFile -ErrorAction SilentlyContinue).Trim()
            if ($vintage -match '^build-[0-9a-f]{16}$' -and (Test-Path (Join-Path $mcpDir "$vintage\index.js"))) {
                $indexJs = Join-Path $mcpDir "$vintage\index.js"
            }
        }
        if (-not $indexJs) { $indexJs = Join-Path $mcpDir "build\index.js" }
        if (-not (Test-Path $indexJs)) {
            Write-Host "  FAIL: no server entry found (neither published vintage via build-current, nor legacy build/index.js)!" -ForegroundColor Red
            exit 1
        }
        Write-Host "  PASS: Build OK ($indexJs)" -ForegroundColor Green

        if ($Quick) {
            Write-Host "[2/2] Skipping tests (-Quick)" -ForegroundColor Gray
            Write-Host ""
            Write-Host "=== Quick validation PASSED ===" -ForegroundColor Green
            exit 0
        }

        # Step 2: Tests (CI config)
        # NOTE: do NOT pass --reporter=verbose. The verbose reporter emits one onTaskUpdate
        # IPC event per test (~12790 events) versus ~654 per-file events with the default
        # reporter. Under the forks pool (4 workers) this can saturate the birpc channel and
        # trip vitest's hardcoded 60s RPC timeout (DEFAULT_TIMEOUT = 6e4, not configurable),
        # making vitest exit non-zero on a fully green tree. The Tests summary line is treated
        # as the source of truth, not the exit code. (dispatch ai-01 c.203/c.204)
        Write-Host "[2/2] Running CI tests (vitest.config.ci.ts)..." -ForegroundColor Yellow
        $testResult = & cmd /c "npx vitest run --config vitest.config.ci.ts 2>&1"
        $vitestExit = $LASTEXITCODE

        exit (Get-VitestVerdict -Output $testResult -ExitCode $vitestExit)
    } finally {
        Pop-Location
    }
}