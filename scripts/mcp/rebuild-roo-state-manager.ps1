#Requires -Version 5.1

<#
.SYNOPSIS
    Rebuild roo-state-manager MCP + sync alwaysAllow configuration

.DESCRIPTION
    Complete rebuild pipeline for roo-state-manager:
    1. Clean old build
    2. npm install + npm run build
    3. Verify the compiled entry exists (build-out/, legacy build/ fallback)
    4. Sync alwaysAllow from reference to Roo mcp_settings.json

    This script should be run after git pull when the MCP has changed,
    or after any schema change that invalidates Roo's auto-approval cache.

.PARAMETER SkipAlwaysAllow
    Skip the alwaysAllow sync step (build only)

.PARAMETER DryRun
    Announce the whole pipeline without running it (#5452). Steps 1 to 3 (clean,
    npm install, npm run build) are printed and skipped: nothing is removed, npm
    is not called, no vintage is published. Step 4 is the real preview of
    Sync-AlwaysAllow.ps1 -DryRun.

.EXAMPLE
    .\rebuild-roo-state-manager.ps1
    Full rebuild + alwaysAllow sync

.EXAMPLE
    .\rebuild-roo-state-manager.ps1 -SkipAlwaysAllow
    Build only, no alwaysAllow sync

.EXAMPLE
    .\rebuild-roo-state-manager.ps1 -DryRun
    Print what a rebuild would do and preview the alwaysAllow sync. Nothing is rebuilt.
#>

[CmdletBinding()]
param(
    [switch]$SkipAlwaysAllow,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$repoRoot = (Get-Item "$PSScriptRoot\..\..").FullName
$mcpDir = Join-Path $repoRoot "mcps\internal\servers\roo-state-manager"
$syncScript = Join-Path $repoRoot "roo-config\scripts\Sync-AlwaysAllow.ps1"

# --- Pre-op guard (#3712) : empeche la destruction silencieuse d'un chemin protege. ---
# Le rebuild detruit volontairement build/ ; le guard est appele en mode Backup pour
# preserver un snapshot pre-destruction dans %USERPROFILE%\.roo-state-manager\preop-backup\.
$guardScript = Join-Path $PSScriptRoot "deploy-preop-guard.ps1"
if (Test-Path -LiteralPath $guardScript) {
    . $guardScript
} else {
    Write-Host "WARN: deploy-preop-guard.ps1 introuvable, pre-op guard desactive." -ForegroundColor Yellow
}

Write-Host "=== Rebuild roo-state-manager ===" -ForegroundColor Cyan
Write-Host "Repo root: $repoRoot"
Write-Host "MCP dir:   $mcpDir"
if ($DryRun) {
    # #5452 : -DryRun covers the WHOLE pipeline. Before it, the switch was read
    # at step 4 only, so a "dry-run" rebuilt and republished for real - and the
    # live MCP wrappers hot-swapped to the vintage it had just published.
    Write-Host "Mode:      DRY-RUN - steps 1 to 3 are announced, not executed; step 4 is a preview." -ForegroundColor Cyan
}
Write-Host ""

# Step 1: Clean (avec garde-fou pre-op)
Write-Host "[1/4] Cleaning old build..." -ForegroundColor Yellow
# #3713: tsc emits to build-out/ (scratch); publish-build.mjs copies it into
# immutable build-<sha>/ vintages behind the build-current marker. Clean the
# scratch dir here; the legacy frozen build/ is deliberately untouched.
$buildDir = Join-Path $mcpDir "build-out"
if ($DryRun) {
    # #5452 : a dry-run removes nothing. The pre-op guard backs the tree up so
    # that the removal below can be undone: it belongs to the removal, and is
    # announced with it.
    if (Test-Path $buildDir) {
        Write-Host "  [dry-run] Would remove: $buildDir (pre-op guard backup first)" -ForegroundColor Gray
    } else {
        Write-Host "  [dry-run] Nothing to clean: $buildDir does not exist" -ForegroundColor Gray
    }
} elseif (Test-Path $buildDir) {
    # #3712 : backup pre-destruction (build-out est regenerable ; les
    # millésimes #3713 ne sont jamais detruits ici — la rétention publish les gère).
    if (Get-Command Invoke-DeployPreOpGuard -ErrorAction SilentlyContinue) {
        $guardResult = Invoke-DeployPreOpGuard -Operation "Remove-Item build (rebuild)" -LiteralPath $buildDir -Mode Backup -RepoRoot $repoRoot
        Write-Host "  [guard] Action=$($guardResult.Action) BackupDir=$($guardResult.BackupDir)" -ForegroundColor DarkGray
        if ($guardResult.Action -eq 'Blocked') {
            Write-Host "  ABORT: pre-op guard refuse la suppression de $buildDir" -ForegroundColor Red
            exit 3
        }
    }
    Remove-Item -Recurse -Force $buildDir
    Write-Host "  Removed $buildDir" -ForegroundColor Gray
} else {
    Write-Host "  No build directory to clean" -ForegroundColor Gray
}

# Step 2: Install + Build
Write-Host "[2/4] npm install..." -ForegroundColor Yellow
if ($DryRun) {
    # #5452 : announced, never run. `npm run build` is not a local compile:
    # scripts/publish-build.mjs copies build-out/ into an immutable build-<id>/
    # vintage and switches the build-current marker to it, and every live MCP
    # wrapper hot-swaps to that vintage (#3713). The id is the hash of the
    # emitted tree: it exists only once the build has run.
    Write-Host "  [dry-run] Would run: npm install (in $mcpDir)" -ForegroundColor Gray
    Write-Host "[3/4] npm run build..." -ForegroundColor Yellow
    Write-Host "  [dry-run] Would run: npm run build (in $mcpDir)" -ForegroundColor Gray
    Write-Host "  [dry-run] Would publish a new vintage build-<sha16> under $mcpDir and switch build-current to it (id = hash of the emitted tree, known only after the build)" -ForegroundColor Gray
    $markerFile = Join-Path $mcpDir "build-current"
    if (Test-Path -LiteralPath $markerFile) {
        try {
            # Get-Content -Raw answers $null for an empty file: a bare .Trim() would
            # report "empty" as "unreadable".
            $markerRaw = Get-Content -LiteralPath $markerFile -Raw
            $currentVintage = if ($null -ne $markerRaw -and $markerRaw.Trim()) { $markerRaw.Trim() } else { '<empty>' }
        } catch { $currentVintage = 'unreadable' }
        Write-Host "  [dry-run] build-current points to: $currentVintage (left as is)" -ForegroundColor Gray
    } else {
        Write-Host "  [dry-run] no build-current marker here: legacy pipeline, nothing to switch" -ForegroundColor Gray
    }
} else {
    Push-Location $mcpDir
    try {
        # cmd-layer stderr merge (#3731 class): PS 5.1 `2>&1` on a native + EAP=Stop
        # turns stderr warnings into a terminating NativeCommandError
        & cmd /c "npm install 2>&1" | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Host "  ERROR: npm install failed" -ForegroundColor Red
            exit 1
        }
        Write-Host "  npm install OK" -ForegroundColor Green

        Write-Host "[3/4] npm run build..." -ForegroundColor Yellow
        # #5453: keep the build output instead of discarding it. publish-build.mjs
        # reports which vintages it lifts, keeps or prunes ("[publish-build] lift|
        # keep|pruned ..."); behind `| Out-Null` those lines were lost on this path,
        # so the retention criterion could not be read after a rebuild. The full
        # output goes to a log file and the [publish-build] lines are echoed.
        $buildOutput = @(& cmd /c "npm run build 2>&1")
        $buildExit = $LASTEXITCODE
        # The path is built inside the try: with TEMP unset or empty, Join-Path
        # throws, and a log that cannot be written must never fail the rebuild.
        try {
            $buildLog = Join-Path $env:TEMP ("rebuild-roo-state-manager-build-{0}.log" -f (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ'))
            [System.IO.File]::WriteAllLines($buildLog, [string[]]$buildOutput, (New-Object System.Text.UTF8Encoding($false)))
            Write-Host "  build log: $buildLog" -ForegroundColor Gray
        } catch {
            Write-Host "  build log not written (non-fatal): $($_.Exception.Message)" -ForegroundColor Yellow
        }
        foreach ($line in $buildOutput) {
            if ("$line" -match '^\[publish-build\] ') { Write-Host "  $line" -ForegroundColor Gray }
        }
        if ($buildExit -ne 0) {
            Write-Host "  ERROR: npm run build failed (exit $buildExit) - last lines of the build output:" -ForegroundColor Red
            $buildOutput | Select-Object -Last 20 | ForEach-Object { Write-Host "    $_" -ForegroundColor Red }
            exit 1
        }

        # Verify output — scratch dir first, legacy fixed path second (pre-#3713
        # submodule on a not-yet-upgraded checkout still emits build/).
        $indexJs = Join-Path $buildDir "index.js"
        if (-not (Test-Path $indexJs)) {
            # #5456: PowerShell 5.1 Join-Path takes two positionals - nest the calls.
            $indexJs = Join-Path (Join-Path $mcpDir "build") "index.js"
        }
        if (Test-Path $indexJs) {
            $size = (Get-Item $indexJs).Length
            Write-Host "  Build OK - $indexJs ($size bytes)" -ForegroundColor Green
        } else {
            Write-Host "  ERROR: no index.js found after build (neither build-out/ nor legacy build/)" -ForegroundColor Red
            exit 1
        }
    } finally {
        Pop-Location
    }
}

# Step 4: Sync alwaysAllow
if (-not $SkipAlwaysAllow) {
    Write-Host "[4/4] Syncing alwaysAllow...$(if ($DryRun) { ' (dry-run preview)' })" -ForegroundColor Yellow
    if (Test-Path $syncScript) {
        # #5452 : a switch goes through a HASHTABLE splat. Splatting an array
        # passes "-DryRun" as a positional string: it lands in the first
        # positional parameter of Sync-AlwaysAllow.ps1 (-ReferenceFile), which
        # answers "Reference file not found: -DryRun" and exits 1.
        $syncArgs = @{}
        if ($DryRun) { $syncArgs.DryRun = $true }
        & $syncScript @syncArgs
        # #3639: the sync refuses (exit 2) when no active seat is determinable
        # and fails post-write verification with exit 3. Swallowing those here
        # would report "Rebuild complete" over a sync that wrote nothing.
        # #5452: a sync that returns without `exit` is a success. A dry-run runs
        # no native command before this point, so $LASTEXITCODE is null here -
        # null is not an exit code, only a non-zero value is a refusal.
        if ($null -ne $LASTEXITCODE -and $LASTEXITCODE -ne 0) {
            Write-Host "  ERROR: alwaysAllow sync failed (exit $LASTEXITCODE)" -ForegroundColor Red
            exit $LASTEXITCODE
        }
        Write-Host "  alwaysAllow sync complete" -ForegroundColor Green
    } else {
        Write-Host "  WARNING: Sync-AlwaysAllow.ps1 not found at $syncScript" -ForegroundColor Yellow
        Write-Host "  Skipping alwaysAllow sync. Run manually after restart." -ForegroundColor Yellow
    }
} else {
    Write-Host "[4/4] Skipping alwaysAllow sync (--SkipAlwaysAllow)" -ForegroundColor Gray
}

Write-Host ""
if ($DryRun) {
    # #5452 : the dry-run banner says what it did. The restart notes below are
    # about a build that a dry-run never produces.
    Write-Host "=== Dry-run complete: nothing removed, nothing rebuilt, nothing published ===" -ForegroundColor Green
    exit 0
}
Write-Host "=== Rebuild complete ===" -ForegroundColor Green
Write-Host ""
Write-Host "IMPORTANT (pre-#3713 legacy path): restart VS Code to load the new build." -ForegroundColor Magenta
Write-Host "Vintage pipeline (#3713, marker present): live v5 wrappers hot-swap on publish - no restart owed." -ForegroundColor DarkGray
