<#
    Plafond de STOCK des arbres de grain Vibe (#5541) -- harness comportemental.

    Le feeder borne le nombre d'arbres de grain presents (stock, pas debit) :
    au plafond, aucune creation ; le feeder ne retire rien.

    Ce harness execute le VRAI feeder dans un etage de test (stubs de l'organe
    de re-mesure, de l'organe d'atterrissage et du worker ; aucun Mistral,
    aucun reseau) et verifie :
      A. au plafond : aucun arbre cree, la liste des grains fusionnes est
         ecrite au journal (la plus ancienne d'abord) ;
      B. un grain sous le plafond : l'arbre est cree ;
      C. plafond atteint EN COURS de tick : le grain suivant n'est pas cree,
         le grain deja lance va a sa fin ;
      D. registre illisible : plafond AVEUGLE, le feeder s'arrete (exit 1) et
         ne cree rien ;
      E. au plafond, un grain dont l'arbre EXISTE part quand meme (il ne cree
         rien et peut faire baisser le stock) ; un grain sans arbre est
         ajourne SANS payer sa garde d'atterrissage et reste en file.

    Les scenarios A, B et D utilisent -NoLandingGate (la garde d'atterrissage
    a son propre harness) et -DryRun : l'arbre est prepare puis le payload affiche, sans
    post ni worker. Le scenario C utilise le mode reel avec un organe d'atter-
    rissage stub qui ENREGISTRE le grain dans le registre -- comme le vrai
    `vibe_landing.py` (reconcile) le fait avant la creation.

    Usage :
      pwsh -File scripts/testing/harness/test-vibe-feeder-grain-ceiling.ps1
#>

$ErrorActionPreference = 'Continue'

$script:TestsPassed = 0
$script:TestsFailed = 0

function Assert-Equal {
    param([string]$TestName, $Expected, $Actual)
    if ($Expected -eq $Actual) {
        Write-Host ("  PASS: {0} (expected={1}, got={2})" -f $TestName, $Expected, $Actual) -ForegroundColor Green
        $script:TestsPassed++
    } else {
        Write-Host ("  FAIL: {0} (expected={1}, got={2})" -f $TestName, $Expected, $Actual) -ForegroundColor Red
        $script:TestsFailed++
    }
}

$repoRoot = (Get-Item $PSScriptRoot).Parent.Parent.Parent.FullName
$srcPath = Join-Path $repoRoot 'scripts/scheduling/vibe-feeder.ps1'
$ceilingPath = Join-Path $repoRoot 'scripts/scheduling/vibe-grain-ceiling.ps1'

# ============================================================================
# Test 1 : static wiring
# ============================================================================
Write-Host "`n=== Test 1: plafond de stock (cablage statique) ===" -ForegroundColor Cyan

$src = Get-Content $srcPath -Raw
Assert-Equal 'plafond declare (defaut 40)'        $true ($src -match '\[int\]\$MaxGrainTrees = 40')
Assert-Equal 'date de reference en dur'            $true ($src -match "\[string\]\`$MaxGrainTreesFrom = '2026-12-29'")
Assert-Equal 'la date de reference n est pas calculee' $false ($src -match 'Get-Date[^)]*MaxGrainTreesFrom')
$iCap   = $src.IndexOf('Test-GrainTreeCeiling -GrainId $Grain.id')
$iAdd   = $src.IndexOf('worktree add $wt')
Assert-Equal 'le plafond precede la creation'      $true ($iCap -gt 0 -and $iAdd -gt 0 -and $iCap -lt $iAdd)
Assert-Equal 'la liste des recyclables est ecrite' $true ($src -match 'grain\(s\) recyclable\(s\) avec preuve encore present\(s\)')
Assert-Equal 'helper absent = fail closed'         $true ($src -match 'helper introuvable')

# ============================================================================
# Test 2 : comportement du vrai feeder
# ============================================================================
Write-Host "`n=== Test 2: le vrai feeder obeit au plafond ===" -ForegroundColor Cyan

$savedEap = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
$root = Join-Path ([System.IO.Path]::GetTempPath()) ("vibe-cap-" + [guid]::NewGuid().ToString('N').Substring(0,8))
try {
    New-Item -ItemType Directory -Path $root -Force | Out-Null

    # L'etage : le feeder en derive son repoRoot de son propre chemin, donc
    # tous les artefacts repoRoot (logs, registre, stubs) vivent dans l'etage.
    $stage = Join-Path $root 'stage'
    New-Item -ItemType Directory -Path (Join-Path $stage 'scripts/scheduling') -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $stage 'outputs/vibe') -Force | Out-Null
    Copy-Item $srcPath (Join-Path $stage 'scripts/scheduling/vibe-feeder.ps1') -Force
    Copy-Item $ceilingPath (Join-Path $stage 'scripts/scheduling/vibe-grain-ceiling.ps1') -Force
    Set-Content -Path (Join-Path $stage 'scripts/scheduling/refresh-vibe-queue.py') -Value "import sys`nsys.exit(0)`n"
    Set-Content -Path (Join-Path $stage 'scripts/scheduling/start-vibe-worker.ps1') -Value "exit 0`n"

    # Organe d'atterrissage stub : `gate <grain>` ENREGISTRE le grain dans le
    # registre (comme le reconcile du vrai vibe_landing.py), `gate --wip` et
    # `land` reussissent sans rien faire.
    $organStub = @'
import datetime, json, os, sys
root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
args = sys.argv[1:]
ledger_path = os.path.join(root, 'outputs', 'vibe', 'landing-ledger.json')
def load():
    try:
        with open(ledger_path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {'grains': {}}
def save(led):
    os.makedirs(os.path.dirname(ledger_path), exist_ok=True)
    tmp = ledger_path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(led, f, indent=1, sort_keys=True)
    os.replace(tmp, ledger_path)
def register(gid, queue_path):
    if not queue_path or not os.path.exists(queue_path):
        return
    with open(queue_path, encoding='utf-8') as f:
        q = json.load(f)
    for g in q.get('grains') or []:
        if g.get('id') != gid:
            continue
        led = load()
        e = led.setdefault('grains', {}).setdefault(gid, {})
        e['state'] = 'RUNNING'
        e['dispatched'] = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        e['worktree'] = g.get('worktree')
        e['branch'] = g.get('branch')
        e['base'] = g.get('baseSha')
        e['issue'] = str(g.get('issue') or '')
        save(led)
if args[:1] == ['gate'] and len(args) > 1 and args[1] != '--wip':
    qp = args[args.index('--queue') + 1] if '--queue' in args else None
    register(args[1], qp)
sys.exit(0)
'@
    [System.IO.File]::WriteAllText((Join-Path $stage 'scripts/scheduling/vibe_landing.py'), $organStub, (New-Object System.Text.UTF8Encoding $false))

    # Runtime : depot git auto-origine (le feeder relit origin/main).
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
    $ledgerPath = Join-Path $stage 'outputs/vibe/landing-ledger.json'

    function New-Queue {
        param([object[]]$Grains)
        $list = foreach ($gr in $Grains) {
            $wt = (Join-Path $root ("wt-" + $gr.id)) -replace '\\', '/'
            [ordered]@{ id = $gr.id; issue = $gr.issue; baseSha = $base0; branch = "wt/vibe-$($gr.id)"; worktree = $wt; payload = "payload $($gr.id)" }
        }
        $q = [ordered]@{ _comment = 'ceiling stage'; grains = @($list) }
        [System.IO.File]::WriteAllText($queuePath, ($q | ConvertTo-Json -Depth 8), (New-Object System.Text.UTF8Encoding $false))
    }

    # Registre fixture : deux arbres presents et fusionnes (compte), un arbre
    # fusionne encore present (recyclable), un grain sans arbre (absent).
    function New-Ledger {
        param([object[]]$Grains)
        $obj = [ordered]@{ _comment = 'fixture'; epoch = '2026-12-07T00:00:00Z'; grains = [ordered]@{} }
        foreach ($g in $Grains) { $obj.grains[$g.id] = $g }
        [System.IO.File]::WriteAllText($ledgerPath, ($obj | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding $false))
    }

    function New-GrainEntry {
        param([string]$Id, [string]$State, [string]$Dispatched, [string]$Worktree)
        [ordered]@{ id = $Id; state = $State; dispatched = $Dispatched; worktree = $Worktree; branch = "wt/$Id"; base = $base0 }
    }

    function Invoke-StagedFeeder {
        param([string[]]$Extra = @())
        $script:logStart = 0
        if (Test-Path $logFile) { $script:logStart = @(Get-Content $logFile -Encoding utf8).Count }
        $childPs = (Get-Command pwsh -ErrorAction SilentlyContinue).Source
        if (-not $childPs) { $childPs = 'powershell' }
        $stagedFeeder = Join-Path $stage 'scripts/scheduling/vibe-feeder.ps1'
        # -MinFreeGiB 0 : la garde d'espace est couverte ailleurs (400 Gio
        # refuserait toute creation sur un runner CI).
        # -CooldownAfterN 0 : le cooldown a son propre harness.
        $null = & $childPs -NoProfile -ExecutionPolicy Bypass -File $stagedFeeder -QueuePath $queuePath -RuntimeDir $rt -MinFreeGiB 0 -CooldownAfterN 0 @Extra 2>&1
        return $LASTEXITCODE
    }
    function Get-RunLog {
        if (-not (Test-Path $logFile)) { return '' }
        return (@(Get-Content $logFile -Encoding utf8) | Select-Object -Skip $script:logStart) -join "`n"
    }

    # Arbres du registre : crees maintenant (donc apres la date de reference).
    $treeA = Join-Path $root 'wt-reg-A'
    $treeB = Join-Path $root 'wt-reg-B'
    $treeM = Join-Path $root 'wt-reg-M'
    foreach ($t in @($treeA, $treeB, $treeM)) { New-Item -ItemType Directory -Path $t -Force | Out-Null }
    $absent = (Join-Path $root 'wt-reg-absent') -replace '\\', '/'

    New-Ledger -Grains @(
        (New-GrainEntry 'g-reg-1' 'HELD'   '2026-12-29T08:00:00Z' $treeA)
        (New-GrainEntry 'g-reg-2' 'HELD'   '2026-12-29T09:00:00Z' $treeB)
        (New-GrainEntry 'g-merged-1' 'MERGED' '2026-12-29T07:00:00Z' $treeM)
        (New-GrainEntry 'g-absent-1' 'HELD' '2026-12-29T10:00:00Z' $absent)
    )

    # ---- scenario A : au plafond, aucune creation, la liste est ecrite ----
    New-Queue @(@{ id = 'g-A'; issue = 100 })
    $rc = Invoke-StagedFeeder -Extra @('-DryRun', '-NoLandingGate', '-MaxGrainTrees', '2')
    $log = Get-RunLog
    Assert-Equal 'A: exits 0'                          0 $rc
    Assert-Equal 'A: NOOP de plafond au journal'        $true ($log -match 'NOOP: plafond de stock atteint')
    Assert-Equal 'A: la liste des fusionnes est ecrite' $true ($log -match 'g-merged-1')
    Assert-Equal 'A: aucun arbre cree'                 $false (Test-Path (Join-Path $root 'wt-g-A'))
    Assert-Equal 'A: le grain reste en file'            $true ((Get-Content $queuePath -Raw -Encoding utf8 | ConvertFrom-Json).grains.id -contains 'g-A')

    # ---- scenario B : un grain sous le plafond, l'arbre est cree ----
    New-Queue @(@{ id = 'g-B'; issue = 100 })
    $rc = Invoke-StagedFeeder -Extra @('-DryRun', '-NoLandingGate', '-MaxGrainTrees', '3')
    $log = Get-RunLog
    Assert-Equal 'B: exits 0'                          0 $rc
    Assert-Equal 'B: le grain est prepare'             $true ($log -match '\[DRY-RUN\] grain pret: g-B')
    Assert-Equal 'B: l arbre est cree'                 $true (Test-Path (Join-Path $root 'wt-g-B'))

    # ---- scenario D : registre illisible = plafond aveugle ----
    [System.IO.File]::WriteAllText($ledgerPath, '{ "grains": ', (New-Object System.Text.UTF8Encoding $false))
    New-Queue @(@{ id = 'g-D'; issue = 100 })
    $rc = Invoke-StagedFeeder -Extra @('-DryRun', '-NoLandingGate', '-MaxGrainTrees', '3')
    $log = Get-RunLog
    Assert-Equal 'D: exits 1 (fail closed)'             1 $rc
    Assert-Equal 'D: le plafond aveugle est signale'    $true ($log -match 'plafond de stock aveugle')
    Assert-Equal 'D: aucun arbre cree'                 $false (Test-Path (Join-Path $root 'wt-g-D'))

    # ---- scenario C : plafond atteint en cours de tick ----
    # Un seul arbre compte au registre : la premiere creation passe, la
    # seconde trouve le plafond (l'arbre cree par la premiere existe et est
    # enregistre par l'organe stub).
    New-Ledger -Grains @(
        (New-GrainEntry 'g-reg-1' 'HELD' '2026-12-29T08:00:00Z' $treeA)
    )
    New-Queue @(@{ id = 'g-C1'; issue = 200 }, @{ id = 'g-C2'; issue = 200 })
    $rc = Invoke-StagedFeeder -Extra @('-MaxParallel', '2', '-MaxGrainTrees', '2')
    $log = Get-RunLog
    Assert-Equal 'C: exits 0'                          0 $rc
    Assert-Equal 'C: le premier grain est dispatche'   $true ($log -match 'DETACHE lance sur grain g-C1')
    Assert-Equal 'C: le premier arbre existe'          $true (Test-Path (Join-Path $root 'wt-g-C1'))
    Assert-Equal 'C: le second arbre n est pas cree'   $false (Test-Path (Join-Path $root 'wt-g-C2'))
    Assert-Equal 'C: le plafond est signale sur g-C2'  $true ($log -match 'plafond de stock atteint sur g-C2')
    Assert-Equal 'C: le second grain reste en file'    $true ((Get-Content $queuePath -Raw -Encoding utf8 | ConvertFrom-Json).grains.id -contains 'g-C2')

    # ---- scenario E : au plafond, un grain dont l'arbre EXISTE part quand meme ----
    # Le plafond borne la CREATION, pas la sortie : un grain dont l'arbre est
    # deja la ne cree rien et peut faire baisser le stock. Seul un grain sans
    # arbre est ajourne — et il est ajourne SANS payer sa garde d'atterrissage.
    $treeE1 = Join-Path $root 'wt-g-E1'
    # Un VRAI worktree git (le feeder reconnait un arbre deja present via
    # `git worktree list`, pas via un simple repertoire) : la branche du grain
    # est celle que la file donne.
    & git -C $rt worktree add $treeE1 -b 'wt/vibe-g-E1' $base0 2>&1 | Out-Null
    New-Ledger -Grains @(
        (New-GrainEntry 'g-E1' 'HELD' '2026-12-29T08:00:00Z' ($treeE1 -replace '\\', '/'))
    )
    New-Queue @(@{ id = 'g-E1'; issue = 300 }, @{ id = 'g-E2'; issue = 300 })
    $rc = Invoke-StagedFeeder -Extra @('-MaxParallel', '2', '-MaxGrainTrees', '1')
    $log = Get-RunLog
    $qAfter = (Get-Content $queuePath -Raw -Encoding utf8 | ConvertFrom-Json).grains.id
    Assert-Equal 'E: exits 0'                            0 $rc
    Assert-Equal 'E: le grain dont l arbre existe part'  $true ($log -match 'DETACHE lance sur grain g-E1')
    Assert-Equal 'E: le grain sans arbre est ajourne'     $true ($log -match 'SKIP g-E2: plafond de stock atteint')
    Assert-Equal 'E: le grain sans arbre reste en file'  $true ($qAfter -contains 'g-E2')
    Assert-Equal 'E: le grain parti a quitte la file'    $false ($qAfter -contains 'g-E1')
}
finally {
    $ErrorActionPreference = $savedEap
    if (Test-Path -LiteralPath $root) {
        Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Write-Host "`n=== Summary ===" -ForegroundColor Cyan
Write-Host ("  Passed: {0}" -f $script:TestsPassed)
Write-Host ("  Failed: {0}" -f $script:TestsFailed)
if ($script:TestsFailed -gt 0) { exit 1 }
Write-Host "ALL TESTS PASSED"
exit 0
