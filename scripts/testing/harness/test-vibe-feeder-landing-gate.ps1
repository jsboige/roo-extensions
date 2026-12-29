<#
.SYNOPSIS
    Behavioral guard for the landing gate wired into vibe-feeder.ps1 (#5541).
.DESCRIPTION
    Measured 07/12 -> 19/12: the feeder dispatched one Vibe grain an hour and no
    relay PR opened in CoursIA. The organ scripts/scheduling/vibe_landing.py
    keeps a ledger per grain and drives it to a PR or a recorded verdict; the
    feeder now consults it before paying for a run:

      gate --wip        exit 4 -> NOOP (landable grains without a PR come first)
                        other non-zero -> ERROR, no dispatch (fail closed)
      gate <grain>      exit 3 -> campaign refused: skip every grain of that
                                  issue for the tick (one call per issue)
                        exit 5 -> grain refused: skip it, try the next
                        other non-zero -> ERROR, the tick stops
      land (detached)   started at every tick, never in -DryRun
      -NoLandingGate    rollback: no land pass, no gate

    This guard EXECUTES the real feeder in real mode against a staged copy
    whose landing organ is a scriptable stub (exit codes read from a control
    file, every call appended to a calls log), with a self-origin runtime and
    a stub worker: no network, no gh, no Mistral.

    The static half pins the order: the WIP gate sits before the pass loop,
    the per-grain gate before every side effect of the loop body (eviction,
    recalage, worktree, sweep), and a missing organ is a refusal.
#>

$ErrorActionPreference = 'Stop'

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

$repoRoot = (Get-Item $PSScriptRoot).Parent.Parent.Parent.FullName
$srcPath = Join-Path $repoRoot 'scripts/scheduling/vibe-feeder.ps1'
$ceilingPath = Join-Path $repoRoot 'scripts/scheduling/vibe-grain-ceiling.ps1'
$src = Get-Content $srcPath -Raw

# ============================================================================
# Test 1: static wiring
# ============================================================================
Write-Host "`n=== Test 1: landing gate wiring (static) ===" -ForegroundColor Cyan

Assert-Equal 'rollback switch -NoLandingGate declared'   $true ($src -match '\[switch\]\$NoLandingGate')
Assert-Equal 'organ path is vibe_landing.py'             $true ($src -match "Join-Path \`$scriptDir 'vibe_landing\.py'")
$wipIdx = $src.IndexOf("-GateArgs @('--wip')")
$loopIdx = $src.IndexOf('for ($pass = 1')
Assert-Equal 'WIP gate precedes the pass loop'           $true ($wipIdx -gt 0 -and $loopIdx -gt $wipIdx)
$grainGateIdx = $src.IndexOf("-GateArgs @(`$g.id, '--queue', `$QueuePath)")
$evictIdx = $src.IndexOf('EVICT ')
$recaleIdx = $src.IndexOf('Update-StaleGrainBase -Grain $g')
$prepIdx = $src.IndexOf('Prepare-Worktree -Grain $g')
Assert-Equal 'grain gate precedes the eviction guard'    $true ($grainGateIdx -gt 0 -and $evictIdx -gt $grainGateIdx)
Assert-Equal 'grain gate precedes the recalage'          $true ($grainGateIdx -gt 0 -and $recaleIdx -gt $grainGateIdx)
Assert-Equal 'grain gate precedes the worktree creation' $true ($grainGateIdx -gt 0 -and $prepIdx -gt $grainGateIdx)
$landIdx = $src.IndexOf('    Start-LandingPass')
$vivIdx = $src.IndexOf('$vivants = Get-LiveWorkerCount')
Assert-Equal 'land pass starts before the busy NOOP'     $true ($landIdx -gt 0 -and $vivIdx -gt $landIdx)

# ============================================================================
# Test 2: behavioral -- the real feeder against a scriptable organ
# ============================================================================
Write-Host "`n=== Test 2: the real feeder obeys the landing organ ===" -ForegroundColor Cyan

$savedEap = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
$root = Join-Path ([System.IO.Path]::GetTempPath()) ("vibe-lg-" + [guid]::NewGuid().ToString('N').Substring(0,8))
$logFile = ''
$rt = ''
try {
    New-Item -ItemType Directory -Path $root -Force | Out-Null
    $stage = Join-Path $root 'stage'
    New-Item -ItemType Directory -Path (Join-Path $stage 'scripts/scheduling') -Force | Out-Null
    Copy-Item $srcPath (Join-Path $stage 'scripts/scheduling/vibe-feeder.ps1') -Force
    Copy-Item $ceilingPath (Join-Path $stage 'scripts/scheduling/vibe-grain-ceiling.ps1') -Force
    Set-Content -Path (Join-Path $stage 'scripts/scheduling/refresh-vibe-queue.py') -Value "import sys`nsys.exit(0)`n"
    Set-Content -Path (Join-Path $stage 'scripts/scheduling/start-vibe-worker.ps1') -Value "exit 0`n"
    $stubPath = Join-Path $stage 'scripts/scheduling/vibe_landing.py'
    $stub = @'
import json, os, sys
root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
args = sys.argv[1:]
with open(os.path.join(root, 'landing-calls.log'), 'a', encoding='utf-8') as f:
    f.write(' '.join(args) + '\n')
with open(os.path.join(root, 'landing-stub.json'), encoding='utf-8') as f:
    ctl = json.load(f)
if args[:1] == ['land']:
    sys.exit(0)
if args[:2] == ['gate', '--wip']:
    print('WIP stub rc', ctl.get('wip', 0))
    sys.exit(ctl.get('wip', 0))
if args[:1] == ['gate'] and len(args) > 1:
    rc = ctl.get('grains', {}).get(args[1], ctl.get('default', 0))
    print('GATE stub', args[1], 'rc', rc)
    sys.exit(rc)
sys.exit(2)
'@
    [System.IO.File]::WriteAllText($stubPath, $stub, (New-Object System.Text.UTF8Encoding $false))
    $ctlPath = Join-Path $stage 'landing-stub.json'
    $callsPath = Join-Path $stage 'landing-calls.log'

    $rt = Join-Path $root 'rt'
    & git init -q --initial-branch=main $rt
    & git -C $rt config user.email 't@t'
    & git -C $rt config user.name 't'
    Set-Content -Path (Join-Path $rt 'f.txt') -Value 'base0'
    & git -C $rt add f.txt
    & git -C $rt commit -qm base0
    $base0 = (& git -C $rt rev-parse HEAD).Trim()
    & git -C $rt remote add origin $rt
    & git -C $rt fetch -q origin main

    $queuePath = Join-Path $root 'queue.json'
    $logFile = Join-Path $stage ("outputs/scheduling/logs/vibe-feeder-{0}.log" -f (Get-Date -Format yyyyMMdd))

    function New-Queue {
        param([object[]]$Grains)
        $list = foreach ($gr in $Grains) {
            $wt = (Join-Path $root ("wt-" + $gr.id)) -replace '\\', '/'
            [ordered]@{ id = $gr.id; issue = $gr.issue; baseSha = $base0; branch = "wt/vibe-$($gr.id)"; worktree = $wt; wtHead = $base0; payload = "[WAKE-VIBE] $($gr.id)`nbaseSha: $base0" }
        }
        $q = [ordered]@{ _comment = 'landing gate stage'; grains = @($list) }
        [System.IO.File]::WriteAllText($queuePath, ($q | ConvertTo-Json -Depth 8), (New-Object System.Text.UTF8Encoding $false))
    }
    function Set-Stub {
        param([int]$Wip = 0, [hashtable]$Grains = @{})
        $ctl = @{ wip = $Wip; grains = $Grains; default = 0 }
        [System.IO.File]::WriteAllText($ctlPath, ($ctl | ConvertTo-Json -Depth 4), (New-Object System.Text.UTF8Encoding $false))
        if (Test-Path $callsPath) { Remove-Item $callsPath -Force }
    }
    function Invoke-StagedFeeder {
        param([string[]]$Extra = @())
        $script:logStart = 0
        if (Test-Path $logFile) { $script:logStart = @(Get-Content $logFile -Encoding utf8).Count }
        $childPs = (Get-Command pwsh -ErrorAction SilentlyContinue).Source
        if (-not $childPs) { $childPs = 'powershell' }
        $stagedFeeder = Join-Path $stage 'scripts/scheduling/vibe-feeder.ps1'
        # -MinFreeGiB 0: the disk guard is covered elsewhere. -CooldownAfterN 0:
        # the scenarios reuse ids, the cooldown has its own harness.
        $null = & $childPs -NoProfile -ExecutionPolicy Bypass -File $stagedFeeder -QueuePath $queuePath -RuntimeDir $rt -MinFreeGiB 0 -CooldownAfterN 0 @Extra 2>&1
        return $LASTEXITCODE
    }
    function Get-RunLog {
        if (-not (Test-Path $logFile)) { return '' }
        return (@(Get-Content $logFile -Encoding utf8) | Select-Object -Skip $script:logStart) -join "`n"
    }
    function Get-Calls {
        if (-not (Test-Path $callsPath)) { return @() }
        return @(Get-Content $callsPath -Encoding utf8)
    }
    function Wait-LandCall {
        foreach ($i in 1..30) {
            if (@(Get-Calls | Where-Object { $_ -like 'land --log *' }).Count -gt 0) { return $true }
            Start-Sleep -Milliseconds 500
        }
        return $false
    }

    # ---- scenario A: WIP refused -> NOOP, no dispatch, land still started ----
    Set-Stub -Wip 4
    New-Queue @(@{ id = 'g-A'; issue = 100 })
    $rc = Invoke-StagedFeeder
    $log = Get-RunLog
    Assert-Equal 'A: exits 0'                               0 $rc
    Assert-Equal 'A: NOOP on landable grains without PR'    $true ($log -match 'NOOP: grains livrables sans PR')
    Assert-Equal 'A: no dispatch'                           $false ($log -match 'DETACHE lance sur grain')
    Assert-Equal 'A: land pass launched'                    $true ($log -match 'passe land DETACHEE lancee')
    Assert-Equal 'A: the organ received land --log'         $true (Wait-LandCall)
    Assert-Equal 'A: no grain gate consulted'               0 @(Get-Calls | Where-Object { $_ -like 'gate g-*' }).Count

    # ---- scenario B: WIP instrument failure -> exit 1, no dispatch ----
    Set-Stub -Wip 1
    New-Queue @(@{ id = 'g-A'; issue = 100 })
    $rc = Invoke-StagedFeeder
    $log = Get-RunLog
    Assert-Equal 'B: exits 1 (fail closed)'                 1 $rc
    Assert-Equal 'B: logs the WIP failure'                  $true ($log -match 'garde WIP en echec')
    Assert-Equal 'B: no dispatch'                           $false ($log -match 'DETACHE lance sur grain')

    # ---- scenario C: campaign refused -> its grains skipped at one call ----
    Set-Stub -Wip 0 -Grains @{ 'g-A' = 3; 'g-C' = 0 }
    New-Queue @(@{ id = 'g-A'; issue = 100 }, @{ id = 'g-B'; issue = 100 }, @{ id = 'g-C'; issue = 200 })
    $rc = Invoke-StagedFeeder
    $log = Get-RunLog
    $calls = Get-Calls
    Assert-Equal 'C: exits 0'                               0 $rc
    Assert-Equal 'C: g-A skipped, campaign refused'         $true ($log -match 'SKIP g-A: campagne #100 refusee')
    Assert-Equal 'C: g-B never gated (same campaign)'       0 @($calls | Where-Object { $_ -like 'gate g-B *' }).Count
    Assert-Equal 'C: g-B not dispatched'                    $false ($log -match 'DETACHE lance sur grain g-B')
    Assert-Equal 'C: g-C dispatched'                        $true ($log -match 'DETACHE lance sur grain g-C')
    Assert-Equal 'C: g-C gated with the queue path'         1 @($calls | Where-Object { $_ -like "gate g-C --queue *" }).Count
    $qC = Get-Content $queuePath -Raw -Encoding utf8 | ConvertFrom-Json
    Assert-Equal 'C: refused grains stay queued'            'g-A,g-B' ((@($qC.grains) | ForEach-Object { $_.id }) -join ',')

    # ---- scenario D: grain refused (unlanded work) -> next grain ----
    Set-Stub -Wip 0 -Grains @{ 'g-D' = 5; 'g-E' = 0 }
    New-Queue @(@{ id = 'g-D'; issue = 300 }, @{ id = 'g-E'; issue = 300 })
    $rc = Invoke-StagedFeeder
    $log = Get-RunLog
    Assert-Equal 'D: exits 0'                               0 $rc
    Assert-Equal 'D: g-D skipped (unlanded work)'           $true ($log -match 'SKIP g-D: travail non livre')
    Assert-Equal 'D: g-D not dispatched'                    $false ($log -match 'DETACHE lance sur grain g-D')
    Assert-Equal 'D: g-E (same issue) still dispatched'     $true ($log -match 'DETACHE lance sur grain g-E')
    Assert-Equal 'D: g-D worktree never created'            $false (Test-Path (Join-Path $root 'wt-g-D'))

    # ---- scenario E: grain gate instrument failure -> tick stops ----
    Set-Stub -Wip 0 -Grains @{ 'g-F' = 1 }
    New-Queue @(@{ id = 'g-F'; issue = 400 }, @{ id = 'g-G'; issue = 500 })
    $rc = Invoke-StagedFeeder
    $log = Get-RunLog
    Assert-Equal 'E: exits 1 (fail closed)'                 1 $rc
    Assert-Equal 'E: logs the gate failure'                 $true ($log -match "garde d'atterrissage en echec sur g-F")
    Assert-Equal 'E: nothing dispatched, g-G included'      $false ($log -match 'DETACHE lance sur grain')

    # ---- scenario F: -NoLandingGate -> no organ call, dispatch proceeds ----
    Set-Stub -Wip 4 -Grains @{ 'g-H' = 3 }
    New-Queue @(@{ id = 'g-H'; issue = 600 })
    $rc = Invoke-StagedFeeder -Extra @('-NoLandingGate')
    $log = Get-RunLog
    Assert-Equal 'F: exits 0'                               0 $rc
    Assert-Equal 'F: rollback logged'                       $true ($log -match 'garde d.atterrissage DESACTIVEE')
    Assert-Equal 'F: no land pass'                          $false ($log -match 'passe land DETACHEE')
    Assert-Equal 'F: no gate call'                          0 @(Get-Calls | Where-Object { $_ -like 'gate *' }).Count
    Assert-Equal 'F: dispatch proceeds'                     $true ($log -match 'DETACHE lance sur grain g-H')

    # ---- scenario G: DryRun -> gates consulted, no land pass ----
    Set-Stub -Wip 0
    New-Queue @(@{ id = 'g-I'; issue = 700 })
    $rc = Invoke-StagedFeeder -Extra @('-DryRun')
    $log = Get-RunLog
    Assert-Equal 'G: exits 0'                               0 $rc
    Assert-Equal 'G: no land pass in DryRun'                $false ($log -match 'passe land DETACHEE')
    Assert-Equal 'G: grain gate consulted in DryRun'        1 @(Get-Calls | Where-Object { $_ -like 'gate g-I *' }).Count
    Assert-Equal 'G: grain printed, not dispatched'         $true ($log -match '\[DRY-RUN\] grain pret: g-I')

    # ---- scenario H: organ missing -> refusal, no dispatch ----
    Remove-Item $stubPath -Force
    New-Queue @(@{ id = 'g-J'; issue = 800 })
    $rc = Invoke-StagedFeeder
    $log = Get-RunLog
    Assert-Equal 'H: exits 1 (no organ, no paid run)'       1 $rc
    Assert-Equal 'H: names the missing organ'               $true ($log -match "garde d'atterrissage indisponible")
    Assert-Equal 'H: no dispatch'                           $false ($log -match 'DETACHE lance sur grain')
}
finally {
    $ErrorActionPreference = $savedEap
    if ($TestsFailed -gt 0 -and $logFile -and (Test-Path $logFile)) {
        Write-Host "`n--- feeder log tail (failure forensics) ---" -ForegroundColor Yellow
        Get-Content $logFile -Tail 40 -Encoding utf8 | ForEach-Object { Write-Host "  $_" }
    }
    if (Test-Path $root) {
        if ($rt -and (Test-Path $rt)) {
            Get-ChildItem -Path $root -Directory -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -like 'wt-g-*' } |
                ForEach-Object { & git -C $rt worktree remove --force $_.FullName 2>$null }
        }
        # the detached land stub may still hold a handle for a moment
        Start-Sleep -Milliseconds 500
        Remove-Item -Recurse -Force $root -ErrorAction SilentlyContinue
    }
}

# ============================================================================
Write-Host "`n=== Summary ===" -ForegroundColor Cyan
Write-Host "  Passed: $TestsPassed" -ForegroundColor Green
Write-Host "  Failed: $TestsFailed" -ForegroundColor $(if ($TestsFailed -gt 0) { 'Red' } else { 'Green' })
if ($TestsFailed -gt 0) { exit 1 }
Write-Host "ALL TESTS PASSED" -ForegroundColor Green
exit 0
