<#
.SYNOPSIS
    Dispatche un [WAKE-VIBE] vers workspace-CoursIA (lane Mistral Vibe po-2025) — drainer deterministe durable.

.DESCRIPTION
    Lance par la schtask durable Vibe-Feeder (PT1H/P365D, #3202). AUCUN LLM interne :
    le grain vient d'une file de travail (feeder-queue.json) alimentee par les coordinateurs.
    PURE DISPATCH : ne modifie aucun depot, ne pousse rien ; ecrit le dashboard CoursIA
    et retire de la file le grain poste (consommation, review #3518 C1).

    Le post se fait via le serveur roo-state-manager en stdio (pattern Publish-HealthNote,
    #3513 — spawn de mcp-wrapper.cjs, stdin ouvert jusqu'a la reponse tools/call id:3,
    deadline 150 s). PAS de claude -p : le mode headless ne charge pas le MCP et coute
    ~0.59 $/tick (mesure 08/09) pour un raisonnement que ce drainer fait en PowerShell.

    Garde run-in-flight : si un run Vibe s'est termine (PROMPT_OK|PROMPT_TIMEOUT|
    HarnessCommand exited) ou a demarre dans les 30 dernieres minutes, le drainer NOOP
    (conservateur — jamais de double-burn ; peut NOOP a tort, jamais bruler deux fois).

.PARAMETER DryRun
    Prepare le grain (worktree) + construit le payload et l'AFFICHE, sans poster.
    Permet de verifier le mecanisme sans declencher un run Mistral payant.

.PARAMETER QueuePath
    Chemin de la file de travail. Defaut : <repo>\outputs\vibe\feeder-queue.json

.PARAMETER TimeoutSec
    Deadline du post stdio (defaut 150).

.PARAMETER RuntimeDir
    Repertoire du clone de runtime CoursIA dont les worktrees partent.
    Defaut : D:\dev\CoursIA-vibe-runtime. Expose en parametre pour le harnais
    comportemental (test-vibe-feeder-eviction.ps1, review #3756 M1) : sans lui,
    le test ne peut pas executer le feeder reel hors de la machine de prod.

.PARAMETER CooldownAfterN
    Cooldown gisements : nombre de relances sans progres des findings (meme
    empreinte de fichiers cibles) qui met un gisement hors rotation. Defaut 2
    (cas mesure 11/10 : g1-residu-petits-domaines, 4 lancements 05:11->05:55Z,
    memes 10 findings). Valeur < 1 eteint le mecanisme.

.PARAMETER CooldownHours
    Duree bornee de la sortie de rotation ; le gisement revient ensuite au
    pool. Defaut 24. Sert aussi d'horizon memoire des relances comptees.
    Valeur < 1 eteint le mecanisme.

.PARAMETER NoLandingGate
    Retour arriere de la garde d'atterrissage (#5541) : ni passe `land`
    detachee, ni `gate --wip`, ni garde par grain. Sans ce switch, aucun
    dispatch ne part sans l'organe vibe_landing.py (fail closed).

.PARAMETER MaxGrainTrees
    Plafond de STOCK des arbres de grain (#5541) : nombre maximum d'arbres de
    grain presents (worktree existant) dont la PR n'est pas fusionnee, crees a
    partir de $MaxGrainTreesFrom. Au plafond, AUCUNE creation ; le tick ne
    paie pas la garde d'atterrissage d'un grain qu'il ne peut pas creer.
    Defaut 40. Valeur < 1 eteint le mecanisme.

.PARAMETER MaxGrainTreesFrom
    Date de reference du plafond de stock, ECRITE EN DUR (defaut 2026-12-29) :
    « aujourd'hui 00:00Z » remettrait le compte a zero chaque nuit. Les
    arbres anterieurs ne comptent pas (ils relevent du recyclage #5400).
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$PostVisibility,
    [string]$QueuePath = '',
    [int]$TimeoutSec = 150,
    [string]$RuntimeDir = 'D:\dev\CoursIA-vibe-runtime',
    [int]$MaxParallel = 1,
    # Cooldown gisements (mandat coordinateur 11/10, cas mesure g1-residu-
    # petits-domaines : 4 lancements 05:11->05:55Z, memes 10 findings a chaque
    # fois). Un gisement relance $CooldownAfterN fois SANS progres des findings
    # sort de la rotation $CooldownHours, puis revient au pool. N<1 ou
    # heures<1 = mecanisme eteint.
    [int]$CooldownAfterN = 2,
    [int]$CooldownHours = 24,
    # Garde d'espace (pression disque D:, demande Maintenance 29/11) : aucune
    # creation d'arbre de grain quand le volume qui le porte a moins de
    # $MinFreeGiB Gio libres. Libre illisible = garde aveugle = tick arrete.
    [double]$MinFreeGiB = 400,
    # Plafond de STOCK des arbres de grain (#5541, GO ai-01 29/12) : question
    # de stockage, pas de debit. Compte = arbres de grain presents (worktree
    # existant) dont la PR n'est pas fusionnee, crees a partir de la date de
    # reference. Date de reference ECRITE EN DUR : « aujourd'hui 00:00Z »
    # remettrait le compte a zero chaque nuit (demande ai-01 29/12).
    [int]$MaxGrainTrees = 40,
    [string]$MaxGrainTreesFrom = '2026-12-29',
    [switch]$NoLandingGate
)
$ErrorActionPreference = 'Continue'   # Continue : git ecrit du progres sur stderr (fin de pipe), Stop le transformerait en throw
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = (Split-Path (Split-Path $scriptDir -Parent) -Parent)
if (-not $QueuePath) { $QueuePath = Join-Path $repoRoot 'outputs\vibe\feeder-queue.json' }
# Plafond de stock : le census des arbres vit dans un aide separe, dot-source
# ici pour que le test comportemental l'exerce sans executer le drainer.
# HELPER ABSENT = plafond aveugle = AUCUN dispatch (fail closed, comme la
# garde d'atterrissage sans son organe).
$ceilingHelper = Join-Path $scriptDir 'vibe-grain-ceiling.ps1'
if (-not (Test-Path -LiteralPath $ceilingHelper)) {
    Write-Host ("plafond de stock : helper introuvable ({0}) — aucun dispatch" -f $ceilingHelper)
    exit 1
}
. $ceilingHelper
$runtimeDir = $RuntimeDir
$logDir = Join-Path $repoRoot 'outputs\scheduling\logs'
$logFile = Join-Path $logDir ("vibe-feeder-{0}.log" -f (Get-Date -Format yyyyMMdd))
$RsmServerDir = Join-Path $repoRoot 'mcps\internal\servers\roo-state-manager'
$wrapperPath = Join-Path $RsmServerDir 'mcp-wrapper.cjs'
# Verdict de la garde d'espace sur ce tick : $null (rien refuse), 'low', 'blind'.
$script:DiskGuard = $null
# Verdict du plafond de stock sur ce tick (#5541) : $null, 'at-cap', 'blind'.
$script:TreeCeiling = $null
# La liste des grains fusionnes n'est ecrite qu'une fois par tick.
$script:CeilingListLogged = $false
$grainLedgerPath = Join-Path $repoRoot 'outputs\vibe\landing-ledger.json'

# ---------- logging ----------
function Write-FeederLog {
    param([string]$Level, [string]$Text)
    if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyy-MM-dd HH:mm:ss')
    $line = "$stamp [$Level] $Text"
    # Add-Content echoue de facon NON terminante quand un lecteur tient le log
    # sans partage (mesure 08/09 03:15Z : 3 lignes perdues sur un run manuel,
    # feu 02:54Z entierement muet) — EAP=Continue les avale et le tick devient
    # inobservable. Retry court puis fichier de repli : la ligne n'est JAMAIS
    # perdue, le diagnostic reste possible apres coup.
    $written = $false
    foreach ($attempt in 1..2) {
        try {
            Add-Content -Path $logFile -Value $line -Encoding utf8 -ErrorAction Stop
            $written = $true
            break
        } catch { Start-Sleep -Milliseconds 400 }
    }
    if (-not $written) {
        Add-Content -Path "$logFile.sidecar" -Value $line -Encoding utf8 -ErrorAction SilentlyContinue
    }
    Write-Host $line
}

# ---------- run-in-flight guard (conservative) ----------
# -2 min (burst 29/09 soir ; mandat « Mistral quasi non stop ») : runs 2-4,5 min
# (mesure 29/09 : 91-246 s) et le worker lock (exit 75) protege deja du chevauchement
# reel — la garde 30 min etrangleit la cadence a 1 grain/h avec des ticks 15 min.
# Burst 3-workers (arbitrage ai-01 29/09 15:32Z sect.1) : les locks PAR-GRAIN
# (start-vibe-worker.ps1, #17636) font la garde vive — un fichier .lock dont la
# lecture echoue (sharing violation) = un worker VIVANT le detient.
function Get-LiveWorkerCount {
    $n = 0
    foreach ($f in (Get-ChildItem -Path $logDir -Filter 'vibe-worker-*.lock' -ErrorAction SilentlyContinue)) {
        try { $null = [IO.File]::ReadAllText($f.FullName) } catch { $n++ }
    }
    $n
}

# Garde vivante PAR GRAIN pour le sweep (trou trouve en review de la passe 3,
# 03/10) : un worker VIVANT tient le lock vibe-worker-<wtLeaf>.lock en partage
# exclusif (#17636, #3942) -- lock present et ILLISIBLE (sharing violation) =
# detenteur vivant ; lock lisible ou absent = pas de worker (un titulaire mort
# laisse un lock relisible). Nom derive du leaf du worktree exactement comme
# start-vibe-worker.ps1. Sans cette garde, le sweep pouvait stasher et reseter
# un worktree SOUS LES PIEDS d'un worker en cours : budget MP tenu par les
# workers vivants = zero dispatch + worktrees sales = refus de recalage = la
# precondition MEME du sweep. Ce n'est pas un cas exotique, c'est l'etat
# courant pendant que des workers tournent.
function Test-GrainWorkerLive {
    param([object]$Grain)
    if (-not $Grain.worktree) { return $false }
    $leaf = ($Grain.worktree -split '[\\/]')[-1] -replace '[^A-Za-z0-9._-]', ''
    if ([string]::IsNullOrWhiteSpace($leaf)) { return $false }
    $lockPath = Join-Path $logDir ("vibe-worker-{0}.lock" -f $leaf)
    if (-not (Test-Path $lockPath)) { return $false }
    try { $null = [IO.File]::ReadAllText($lockPath); return $false } catch { return $true }
}

function Test-RunInFlight {
    # -2 min (burst 29/09 soir) : le repli DETACHE consomme le grain au lancement,
    # le cas exit-75-boucle (grain en file + worker vivant) n'existe plus — la
    # fenetre n'est plus qu'un anti-rebond listener. Le lock par-grain couvre le
    # chevauchement reel. Valeurs precedentes : 30 min (origine), 7 min (29/09 matin).
    $cut = (Get-Date).ToUniversalTime().AddMinutes(-2)
    $recent = $false
    $sources = @(
        (Get-ChildItem -Path $logDir -Filter 'listener-*.log' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1),
        (Get-ChildItem -Path $logDir -Filter 'vibe-worker-*.log' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1)
    ) | Where-Object { $_ }
    foreach ($src in $sources) {
        $lines = Get-Content -Path $src.FullName -Tail 30 -ErrorAction SilentlyContinue
        foreach ($ln in $lines) {
            if ($ln -match 'PROMPT_OK|PROMPT_TIMEOUT|HarnessCommand exited|SESSION_NEW_FAILED|pickup|Iteration') {
                # Recence = horodatage de la LIGNE ([ISO Z]), pas le mtime du fichier :
                # le heartbeat de chaque tick horaire rafraichit le mtime d'un fichier
                # qui contient des marqueurs de run historiques -> faux "en vol" perpetuel
                # a <30 min de chaque tick (mesure 08/09 : tick SKIP 00:40Z a bloque le dispatch 00:57Z).
                if ($ln -match '^\[(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)\]') {
                    try {
                        $ts = [datetime]::Parse($Matches[1], [Globalization.CultureInfo]::InvariantCulture, 'RoundtripKind')
                        if ($ts.ToUniversalTime() -gt $cut) { $recent = $true }
                    } catch { }
                }
            }
        }
    }
    return $recent
}

# ---------- queue load ----------
# Digest of the queue bytes this process last read or wrote (#4946). The queue
# has other writers (refresh-vibe-queue.py, vibe-refresh-basesha.py, a second
# feeder tick): Write-Queue publishes only when the file still holds those
# bytes, so a stale view can no longer overwrite another writer's queue.
$script:QueueSeenDigest = $null

function Get-QueueDigest {
    param([byte[]]$Bytes)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($sha.ComputeHash($Bytes)) } finally { $sha.Dispose() }
}

function Read-Queue {
    $script:QueueSeenDigest = $null
    if (-not (Test-Path $QueuePath)) {
        Write-FeederLog -Level 'WARN' -Text "queue absente: $QueuePath"
        return $null
    }
    try {
        # One read: the digest and the parsed queue come from the same bytes.
        $bytes = [IO.File]::ReadAllBytes([IO.Path]::GetFullPath($QueuePath))
        $text = [Text.Encoding]::UTF8.GetString($bytes).TrimStart([char]0xFEFF)
        if ([string]::IsNullOrWhiteSpace($text)) { return $null }
        $q = $text | ConvertFrom-Json
        $script:QueueSeenDigest = Get-QueueDigest -Bytes $bytes
        return $q
    } catch {
        Write-FeederLog -Level 'ERROR' -Text "queue illisible: $($_.Exception.Message)"
        return $null
    }
}

function Write-Queue {
    param([object]$Queue)
    # Write alongside the queue so a reader never observes a truncated file.
    # Compare before publishing (#4946): if the queue on disk is no longer the
    # one this process read or last wrote, refuse with a QUEUE_CHANGED throw
    # instead of overwriting the other writer. The window left is only the gap
    # between the compare and Replace; closing it needs a lock, not taken here.
    $target = [IO.Path]::GetFullPath($QueuePath)
    $temp = Join-Path ([IO.Path]::GetDirectoryName($target)) ('.queue-' + [guid]::NewGuid().ToString('N') + '.tmp')
    try {
        $json = $Queue | ConvertTo-Json -Depth 8 -ErrorAction Stop
        $newBytes = (New-Object System.Text.UTF8Encoding $false).GetBytes($json)
        [IO.File]::WriteAllBytes($temp, $newBytes)
        $why = $null
        if (-not $script:QueueSeenDigest) {
            $why = 'aucune lecture de la file dans ce tick'
        } elseif (-not [IO.File]::Exists($target)) {
            $why = 'file disparue depuis la lecture'
        } elseif ((Get-QueueDigest -Bytes ([IO.File]::ReadAllBytes($target))) -ne $script:QueueSeenDigest) {
            $why = 'file reecrite par un autre ecrivain depuis la lecture'
        }
        if ($why) {
            Write-FeederLog -Level 'WARN' -Text "QUEUE_CHANGED: publication refusee ($why)"
            throw "QUEUE_CHANGED: $why"
        }
        [IO.File]::Replace($temp, $target, [NullString]::Value)
        $script:QueueSeenDigest = Get-QueueDigest -Bytes $newBytes
    } finally {
        if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
    }
}

# ---------- cooldown gisements (rotation bornee des relances sans progres) ----------
# Cas mesure 11/10 05:11->05:55Z : g1-residu-petits-domaines dispatche 4 fois,
# chaque run retrouve les MEMES 10 findings (travail NOOP non merge, l'organe
# re-seme le gisement a chaque re-mesure) — 4 runs payes pour 0 nouveau finding.
# Le feeder est le seul composant qui voit ET la relance ET l'empreinte
# re-semee : il porte donc la memoire. Etat dans outputs/vibe/feeder-cooldown.json
# (possede par ce script, l'organe ne le lit pas).
#
# Empreinte de progres = l'ensemble des fichiers cibles (bloc targetPath du
# payload), exactement ce que refresh-vibe-queue.py relit via payload_paths().
# Meme ensemble = meme gisement, rien n'a ete fixe ; ensemble change (fichier
# disparu du re-scan car passe a 0 finding, ou decoupe differente) = le grain
# est un travail materialement different, compteur remis a zero — meme pendant
# un cooldown actif : le cooldown ne retient jamais du travail NOUVEAU.
function Get-GrainFingerprint {
    param([object]$Grain)
    $payload = "$($Grain.payload)"
    $inside = $false
    $paths = @()
    foreach ($ln in ($payload -split "`n")) {
        $s = $ln.Trim()
        if ($s -like 'targetPath*') { $inside = $true; continue }
        if ($inside -and ($s -like 'worktree:*' -or $s -like 'branch:*')) { break }
        if ($inside -and $s.StartsWith('- ')) { $paths += $s.Substring(2).Trim() }
    }
    if ($paths.Count -eq 0) { $paths = @($payload) }   # repli : payload entier
    $text = (($paths | Sort-Object -Unique) -join "`n")
    $sha1 = [System.Security.Cryptography.SHA1]::Create()
    try {
        $hash = ($sha1.ComputeHash([Text.Encoding]::UTF8.GetBytes($text)) | ForEach-Object { $_.ToString('x2') }) -join ''
    } finally { $sha1.Dispose() }
    return $hash
}

# Normalisation UTC d'une valeur d'etat : la String 'o' ecrite par ce script
# (lue telle quelle sous powershell 5.1) OU le DateTime que ConvertFrom-Json
# de pwsh 7 deserialise depuis la meme String. Passer par la stringification
# implicite ("$dt") reformate un DateTimeUtc SANS le suffixe Z -> reparsage en
# heure locale -> biais de l'offset de TZ (mesure 11/10 : +2h sur po-2025, un
# cooldown expire depuis <2h ressuscitait). RoundtripKind preserve le Kind ;
# TryParseExact 'o' couvre nos ecrits, le fallback couvre les formats voisins.
function ConvertTo-UtcDateTime {
    param($Value)
    if ($null -eq $Value) { return [datetime]::MinValue }
    if ($Value -is [datetime]) { return $Value.ToUniversalTime() }
    $dt = [datetime]::MinValue
    $null = [datetime]::TryParseExact("$Value", 'o', [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::RoundtripKind, [ref]$dt)
    if ($dt -eq [datetime]::MinValue) {
        $null = [datetime]::TryParse("$Value", [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::RoundtripKind, [ref]$dt)
    }
    return $dt.ToUniversalTime()
}

function Read-CooldownState {
    # Fail-open : un fichier d'etat casse ou absent ne doit JAMAIS arreter le
    # dispatch — le cooldown est une optimisation de budget, pas une garde de
    # securite. Rend un etat vide, le tick continue sans memoire.
    $p = Join-Path $repoRoot 'outputs\vibe\feeder-cooldown.json'
    if (-not (Test-Path $p)) { return @{ grains = @{} } }
    try {
        $raw = Get-Content -Path $p -Raw -Encoding utf8 | ConvertFrom-Json
        $map = @{}
        if ($raw.grains) {
            foreach ($prop in $raw.grains.PSObject.Properties) { $map[$prop.Name] = $prop.Value }
        }
        return @{ grains = $map }
    } catch {
        Write-FeederLog -Level 'WARN' -Text ("etat cooldown illisible ({0}) — cooldown ignore ce tick" -f $_.Exception.Message)
        return @{ grains = @{} }
    }
}

function Write-CooldownState {
    param([hashtable]$State)
    $dir = Join-Path $repoRoot 'outputs\vibe'
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    $obj = [ordered]@{ _comment = 'cooldown gisements Vibe — possede par vibe-feeder.ps1, ne pas editer a la main'; grains = $State.grains }
    [System.IO.File]::WriteAllText((Join-Path $dir 'feeder-cooldown.json'), ($obj | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding $false))
}

# ---------- arbre clairseme (pression disque D:, 29/11) ----------
# Un arbre de grain complet pese ~1,6 Gio (somme ls-tree, 29/11) ; le worker
# n'en lit qu'une fraction : ses cibles, leurs jumeaux (meme dossier) et les
# outils de scripts/. Apres le `worktree add`, le cone est restreint aux
# dossiers parents des cibles + scripts, .vibe, .claude, .github (le mode cone
# garde toujours les fichiers de la racine et des dossiers ancetres). Les
# commits gardent l'arbre ENTIER (bits skip-worktree) : relais et diff ne
# voient aucune difference. Tout echec laisse l'arbre complet, soit le
# comportement d'avant : le clairsemage est une economie, pas une garde.
# Effet de bord connu : le premier `sparse-checkout set` d'un worktree lie
# pose extensions.worktreeConfig=true dans la config commune du runtime.
function Get-GrainTargetPaths {
    param([object]$Grain)
    $paths = @()
    $inside = $false
    foreach ($ln in ("$($Grain.payload)" -split "`n")) {
        $s = $ln.Trim()
        if ($s -like 'targetPath*') { $inside = $true; continue }
        if ($inside -and ($s -like 'worktree:*' -or $s -like 'branch:*')) { break }
        if ($inside -and $s.StartsWith('- ')) { $paths += ($s.Substring(2).Trim() -replace '\\', '/') }
    }
    return $paths
}

# ---------- garde d'espace (demande Maintenance 29/11) ----------
# Mesure le libre du volume qui porte $Path. $null = illisible (racine UNC,
# lecteur absent, erreur) : l'appelant traite $null comme une garde aveugle.
function Get-FreeGiB {
    param([string]$Path)
    try {
        $root = [IO.Path]::GetPathRoot([IO.Path]::GetFullPath($Path))
        if ([string]::IsNullOrWhiteSpace($root)) { return $null }
        # Lecteur absent : .NET rend 0 au lieu de lever (mesure 29/11) — IsReady tranche.
        $drive = [IO.DriveInfo]::new($root)
        if (-not $drive.IsReady) { return $null }
        return [math]::Round($drive.AvailableFreeSpace / 1GB, 2)
    } catch { return $null }
}

# 'ok' | 'low' | 'blind'. Appelee AVANT chaque ecriture qui fait grossir le
# disque : le `worktree add` (qui ecrit l'arbre ENTIER avant le clairsemage,
# donc aucun credit pour l'economie) et le repli `sparse-checkout disable`.
function Test-DiskRoom {
    param([string]$Path, [string]$GrainId)
    $free = Get-FreeGiB -Path $Path
    if ($null -eq $free) {
        Write-FeederLog -Level 'ERROR' -Text ("{0}: garde d'espace aveugle — libre illisible pour {1}" -f $GrainId, $Path)
        return 'blind'
    }
    if ($free -lt $MinFreeGiB) {
        Write-FeederLog -Level 'WARN' -Text ("{0}: garde d'espace — {1} Gio libres < {2} Gio, aucune creation" -f $GrainId, $free, $MinFreeGiB)
        return 'low'
    }
    Write-FeederLog -Level 'INFO' -Text ("{0}: garde d'espace — {1} Gio libres >= {2} Gio" -f $GrainId, $free, $MinFreeGiB)
    return 'ok'
}

# ---------- plafond de stock des arbres de grain (#5541) ----------
# 'ok' | 'at-cap' | 'blind' | 'off'. Appele AVANT toute creation d'arbre, comme
# Test-DiskRoom -- mais sur le NOMBRE d'arbres de grain, pas sur les Gio. Au
# plafond : rien n'est cree ; un grain deja lance va a sa fin ; le feeder ne
# retire rien. La liste des grains fusionnes (recyclables, avec preuve) est
# ecrite au journal, la plus ancienne d'abord, une fois par tick. Le census est
# REFAIT a chaque appel : un arbre cree plus tot dans le meme tick compte.
# Date de reference du plafond de stock (ecrite en dur dans la configuration du
# feeder). Une seule definition : l'ouverture du tick et la garde du plafond
# lisent la MEME date, sinon la premiere ligne et le verdict pourraient
# diverger.
function Get-CeilingReferenceDate {
    try {
        return [datetime]::ParseExact($MaxGrainTreesFrom, 'yyyy-MM-dd', [cultureinfo]::InvariantCulture)
    } catch {
        return $null
    }
}

function Test-GrainTreeCeiling {
    param([string]$GrainId, $Census)
    if ($MaxGrainTrees -lt 1) { return 'off' }
    $from = Get-CeilingReferenceDate
    if ($null -eq $from) {
        Write-FeederLog -Level 'ERROR' -Text ("{0}: plafond de stock aveugle — date de reference illisible ({1}), attendu yyyy-MM-dd" -f $GrainId, $MaxGrainTreesFrom)
        return 'blind'
    }
    $census = if ($null -ne $Census) { $Census } else { Get-GrainTreeCensus -LedgerPath $grainLedgerPath -From $from -Max $MaxGrainTrees }
    if ($census.State -eq 'blind') {
        Write-FeederLog -Level 'ERROR' -Text ("{0}: plafond de stock aveugle — {1}" -f $GrainId, $census.Note)
        return 'blind'
    }
    if ($census.State -eq 'at-cap') {
        Write-FeederLog -Level 'WARN' -Text ("{0}: plafond de stock — {1}/{2} arbre(s) de grain present(s) dont la PR n'est pas fusionnee, crees depuis {3} ; aucune creation" -f $GrainId, $census.Count, $census.Max, $MaxGrainTreesFrom)
        if (-not $script:CeilingListLogged) {
            $script:CeilingListLogged = $true
            # Ce qui REMPLIT le plafond : les etats, pas la liste des fusionnes
            # (ceux-la ne comptent pas -- les retirer ne fait pas baisser le
            # compte). Sans cette ligne, l'operateur ne sait pas ou agir.
            $byState = @()
            foreach ($k in @($census.ByState.Keys | Sort-Object)) { $byState += ("{0}={1}" -f $k, $census.ByState[$k]) }
            if ($byState.Count -gt 0) {
                Write-FeederLog -Level 'INFO' -Text ("plafond de stock : {0} arbre(s) de grain compte(s) par etat — {1}{2}" -f $census.Count, ($byState -join ', '), $(if ($census.Undated -gt 0) { " (dont {0} a date illisible)" -f $census.Undated } else { '' }))
            }
            $oldest = @($census.Merged | ForEach-Object { "{0} ({1}{2})" -f $_.Id, $_.Dispatched, $(if ($_.PSObject.Properties['State'] -and $_.State -eq 'HELD') { ' HELD, branche poussee + arbre propre' } else { '' }) })
            Write-FeederLog -Level 'INFO' -Text ("plafond de stock : {0} grain(s) recyclable(s) avec preuve encore present(s) (fusionnes ou HELD : branche poussee, arbre propre), les plus anciens d'abord : {1}" -f $oldest.Count, ($oldest -join ', '))
        }
        return 'at-cap'
    }
    Write-FeederLog -Level 'INFO' -Text ("{0}: plafond de stock — {1}/{2} arbre(s) de grain crees depuis {3}" -f $GrainId, $census.Count, $census.Max, $MaxGrainTreesFrom)
    return 'ok'
}

# Retourne $true si l'arbre est utilisable par le worker (clairseme ou complet),
# $false si le repli sur l'arbre complet a ete refuse par la garde d'espace.
function Set-GrainSparse {
    param([object]$Grain, [string]$Worktree)
    $targets = @(Get-GrainTargetPaths -Grain $Grain)
    if ($targets.Count -eq 0) {
        Write-FeederLog -Level 'INFO' -Text ("{0}: aucune cible lisible — arbre complet conserve" -f $Grain.id)
        return $true
    }
    # Une cible a la racine n'ajoute aucun dossier : le cone garde la racine.
    $dirs = @($targets | ForEach-Object { $i = $_.LastIndexOf('/'); if ($i -gt 0) { $_.Substring(0, $i) } } | Sort-Object -Unique)
    $cone = @('scripts', '.vibe', '.claude', '.github') + $dirs
    # Out-Null : la valeur de retour de la fonction est son pipeline.
    git -C $Worktree sparse-checkout set --cone @cone 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Write-FeederLog -Level 'WARN' -Text ("{0}: sparse-checkout refuse (exit {1}) — arbre complet conserve" -f $Grain.id, $LASTEXITCODE)
        return $true
    }
    if (-not (Confirm-GrainTargets -Grain $Grain -Worktree $Worktree)) { return $false }
    if ((git -C $Worktree config --get core.sparseCheckout 2>$null) -eq 'true') {
        Write-FeederLog -Level 'INFO' -Text ("{0}: arbre clairseme sur {1} dossier(s) cible(s)" -f $Grain.id, $dirs.Count)
    }
    return $true
}

# Seule garantie qui compte : chaque cible est dans l'arbre. Un cone faux
# (chemin hors depot, cible absente, casse differente) retombe sur l'arbre
# complet — mais ce repli fait grossir le disque, il passe donc par la garde
# d'espace. Refuse : l'arbre clairseme est garde, le grain n'est pas dispatche,
# et le chemin "deja present" refait ce controle au tick suivant.
function Confirm-GrainTargets {
    param([object]$Grain, [string]$Worktree)
    $targets = @(Get-GrainTargetPaths -Grain $Grain)
    $missing = @($targets | Where-Object { -not (Test-Path -LiteralPath (Join-Path $Worktree $_)) })
    if ($missing.Count -eq 0) { return $true }
    $room = Test-DiskRoom -Path $Worktree -GrainId $Grain.id
    if ($room -ne 'ok') {
        $script:DiskGuard = $room
        Write-FeederLog -Level 'WARN' -Text ("{0}: cible absente de l'arbre clairseme ({1}) — repli sur l'arbre complet refuse par la garde d'espace, grain non dispatche" -f $Grain.id, $missing[0])
        return $false
    }
    git -C $Worktree sparse-checkout disable 2>$null | Out-Null
    Write-FeederLog -Level 'WARN' -Text ("{0}: cible absente de l'arbre clairseme ({1}) — clairsemage retire (exit {2})" -f $Grain.id, $missing[0], $LASTEXITCODE)
    return $true
}

# ---------- worktree prep (git -C runtime, jamais reset) ----------
# Retourne $true si le worktree est pret (cree ou deja present), false sinon.
function Prepare-Worktree {
    param([object]$Grain)
    $wt = $Grain.worktree
    $branch = $Grain.branch
    $base = $Grain.baseSha
    # Grain mal forme : avec un chemin vide, `worktree add "" -b <br> <sha>` laisse
    # git deriver le chemin du commit-ish (worktree exotique <runtime>/<sha> ancre
    # sur un point inattendu) et la session worker retombe sur le cwd du driver —
    # le checkout principal — ou elle committe en parasite. Refus AVANT tout git
    # (mesure 28/09 : grain g2 #17636, run 1,02 $ perdudu + commit sur main local).
    if ([string]::IsNullOrWhiteSpace($wt)) {
        Write-FeederLog -Level 'WARN' -Text ("{0}: champ worktree vide — grain mal forme, re-semer avec un worktree explicite (refus avant tout git)" -f $Grain.id)
        return $false
    }
    if (-not (Test-Path $runtimeDir)) { Write-FeederLog -Level 'ERROR' -Text "runtime absent: $runtimeDir"; return $false }
    # `worktree list` ecrit sur stdout ; pas de 2>&1 (fini de pipe stderr = throw sous Stop).
    # Correspondance ANCRÉE sur le chemin (1er champ), pas une sous-chaine : un
    # Select-String de sous-chaine faisait matcher le voisin `...-petits-domaines-b`
    # pour le grain `...-petits-domaines`, le worktree etait declare "deja present"
    # alors qu'il n'existait pas, et le worker recevait un cwd inexistant
    # (mesure 25/09 : grain #16472 g2 bloque, tick sans dispatch).
    # -match est insensible a la casse (Windows), la frontiere \s|$ evite le prefixe.
    $wtNorm = [regex]::Escape(($wt -replace '\\', '/'))
    $exists = (git -C $runtimeDir worktree list) 2>$null |
              Where-Object { ("$_" -replace '\\', '/') -match "^$wtNorm(\s|$)" }
    if ($exists) {
        Write-FeederLog -Level 'INFO' -Text "worktree deja present: $wt"
        # Un arbre clairseme laisse par un repli refuse (garde d'espace) n'a
        # pas forcement sa cible : le controle est refait, sous la meme garde.
        # Un arbre complet (tous ceux d'avant le clairsemage) ne change pas.
        if ((git -C $wt config --get core.sparseCheckout 2>$null) -eq 'true') {
            return (Confirm-GrainTargets -Grain $Grain -Worktree $wt)
        }
        return $true
    }
    # Garde d'espace AVANT toute creation : `worktree add` ecrit l'arbre entier
    # avant le clairsemage, aucun credit n'est donc pris pour l'economie.
    $room = Test-DiskRoom -Path $wt -GrainId $Grain.id
    if ($room -ne 'ok') { $script:DiskGuard = $room; return $false }
    # Plafond de STOCK (#5541) : apres la garde d'espace, avant toute creation.
    # Au plafond, AUCUN arbre n'est cree ; un grain deja lance va a sa fin. Le
    # census est refait a chaque creation : un arbre cree plus tot dans ce tick
    # compte deja.
    $cap = Test-GrainTreeCeiling -GrainId $Grain.id
    if ($cap -ne 'ok' -and $cap -ne 'off') { $script:TreeCeiling = $cap; return $false }
    $parent = Split-Path $wt -Parent
    if ($parent -and -not (Test-Path $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    # La branche survit souvent au `worktree remove` (il ne la supprime pas, et -d
    # refuse apres squash-merge) : sans repli, `worktree add -b` echoue a CHAQUE
    # tick et le grain est SKIP indefiniment (review #3518 W2).
    $branchExists = (git -C $runtimeDir branch --list $branch) 2>$null
    # Une branche qui survit n'est pas forcement CELLE du grain : les ids sont
    # recycles, et la rattacher telle quelle donnait a Vibe un arbre perime
    # (#4847, mesure 28/11). Resolve-GrainBranch la verifie avant le rattachement.
    if ($branchExists) {
        $resolved = Resolve-GrainBranch -Branch $branch -Base $base -GrainId $Grain.id
        if (-not $resolved) { return $false }
        if ($resolved -eq 'create') { $branchExists = $null }
    }
    if ($branchExists) {
        git -C $runtimeDir worktree add $wt $branch 2>$null
        if ($LASTEXITCODE -eq 0) {
            Write-FeederLog -Level 'INFO' -Text "worktree rattache (branche existante): $wt -> $branch"
            $ready = Set-GrainSparse -Grain $Grain -Worktree $wt
            Write-FeederLog -Level 'INFO' -Text ("{0}: libre apres creation {1} Gio" -f $Grain.id, (Get-FreeGiB -Path $wt))
            return $ready
        }
    } else {
        git -C $runtimeDir worktree add $wt -b $branch $base 2>$null
        if ($LASTEXITCODE -eq 0) {
            Write-FeederLog -Level 'INFO' -Text "worktree cree: $wt -> $branch @ $base"
            $ready = Set-GrainSparse -Grain $Grain -Worktree $wt
            Write-FeederLog -Level 'INFO' -Text ("{0}: libre apres creation {1} Gio" -f $Grain.id, (Get-FreeGiB -Path $wt))
            return $ready
        }
    }
    Write-FeederLog -Level 'ERROR' -Text "worktree add echoue (exit $LASTEXITCODE)"
    return $false
}

function Update-StaleGrainBase {
    param([object]$Grain, [string]$OriginMain)

    if ($Grain.baseSha -eq $OriginMain) { return $true }

    git -C $runtimeDir merge-base --is-ancestor $Grain.baseSha $OriginMain 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-FeederLog -Level 'WARN' -Text ("{0}: ancienne base non ancetre de main — recalage refuse" -f $Grain.id)
        return $false
    }

    # Grain en file SANS worktree : rien a preserver ni a reseter, la recale est
    # un simple update de la file. Sans cette branche, chaque merge sur main
    # perimait TOUS les grains jamais dispatches (SKIP x7 puis NOOP a chaque
    # tick — mesure 13/09 : 0 run pendant ~24 h, recurrence du defaut documente
    # le 11/09).
    if (-not (Test-Path $Grain.worktree)) {
        $Grain.baseSha = $OriginMain
        # Recaler AUSSI wtHead : Prepare-Worktree creera le worktree a la
        # nouvelle base, et un wtHead perime y declencherait une fausse
        # eviction au tick suivant (review #3756 M3). Sur un grain sans
        # proprietes wtHead (schema ante-#3755), l'assignation la cree a la
        # valeur coherente -- le garde devient exact des la creation.
        $Grain.wtHead = $OriginMain
        Write-Queue -Queue $q
        Write-FeederLog -Level 'INFO' -Text ("{0}: baseSha recalee (grain en file, sans worktree) vers {1}" -f $Grain.id, $OriginMain)
        return $true
    }

    $dirty = (git -C $Grain.worktree status --porcelain 2>$null)
    $rcDirty = $LASTEXITCODE
    # Eligibilite mesuree par rapport a MAIN, jamais a l'ancienne base : `baseSha..HEAD`
    # compte aussi les commits que MAIN a pris depuis, donc un worktree deja avance
    # sur main (cas du crash entre le `reset` et la persistance ci-dessous : reboot,
    # kill) y paraissait « avec commits » et restait refuse a chaque tick — le grain
    # bloque en SKIP jusqu'a intervention externe. `$OriginMain..HEAD` ne compte que
    # ce que le worktree porte EN PLUS de main : 0 => rien a preserver, le reset est
    # un no-op et la fenetre de crash se referme d'elle-meme au tick suivant.
    $ahead = (git -C $Grain.worktree rev-list --count "$OriginMain..HEAD" 2>$null)
    if ($dirty -or $rcDirty -ne 0 -or $LASTEXITCODE -ne 0 -or $ahead -ne '0') {
        Write-FeederLog -Level 'WARN' -Text ("{0}: worktree sale ou avec commits propres — recalage automatique refuse" -f $Grain.id)
        return $false
    }

    git -C $Grain.worktree reset --hard $OriginMain 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-FeederLog -Level 'WARN' -Text ("{0}: reset vers main echoue" -f $Grain.id)
        return $false
    }

    $Grain.baseSha = $OriginMain
    # Le reset --hard vient de deplacer HEAD sur la nouvelle base : laisser
    # wtHead a l'ancienne valeur fait lire au tick suivant un HEAD sain comme
    # une generation obsolete, et evince a tort un grain dont le seul crime
    # est un post echoue (review #3756 M3).
    $Grain.wtHead = $OriginMain
    Write-Queue -Queue $q
    Write-FeederLog -Level 'INFO' -Text ("{0}: baseSha recalee dans le tick vers {1}" -f $Grain.id, $OriginMain)
    return $true
}

# ---------- branche de grain perimee (#4847, mesure 28/11) ----------
# Les ids de grain sont RECYCLES (g4..g40 existaient deja en septembre) et la
# branche wt/vibe-<id> survit au `worktree remove`. Prepare-Worktree la
# rattachait telle quelle : mesure 28/11, 28 grains sur 113 en file auraient
# lance Vibe sur un arbre de septembre ou du 23/11 alors que la file annonce la
# base fraiche -- le run edite des notebooks perimes et son relais est refuse.
# Definie APRES Update-StaleGrainBase : le contexte C3-bis des tests extrait la
# PREMIERE ligne `merge-base --is-ancestor` du script, celle de cette fonction-la.
# Retourne 'attach' (branche saine ou realignee sur la base), 'create' (branche
# archivee, a recreer a la base) ou $null (refus journalise, grain SKIP).
function Resolve-GrainBranch {
    param([string]$Branch, [string]$Base, [string]$GrainId)
    # Contient la base : branche de CETTE generation, travail eventuel a reprendre.
    git -C $runtimeDir merge-base --is-ancestor $Base $Branch 2>$null
    if ($LASTEXITCODE -eq 0) { return 'attach' }
    $tip = "$((git -C $runtimeDir rev-parse --verify -q $Branch) 2>$null)".Trim()
    if ($tip -notmatch '^[0-9a-f]{40}$') {
        Write-FeederLog -Level 'ERROR' -Text ("{0}: branche {1} illisible — rattachement refuse" -f $GrainId, $Branch)
        return $null
    }
    # Sortie dans un autre worktree : la deplacer ou la renommer changerait la
    # tete de CET arbre (`branch -m` suit les worktrees). On ne touche a rien.
    $checkedOut = @((git -C $runtimeDir worktree list --porcelain) 2>$null) -contains "branch refs/heads/$Branch"
    if ($checkedOut) {
        Write-FeederLog -Level 'WARN' -Text ("{0}: branche perimee {1} sortie dans un autre worktree — rattachement refuse" -f $GrainId, $Branch)
        return $null
    }
    git -C $runtimeDir merge-base --is-ancestor $Branch $Base 2>$null
    if ($LASTEXITCODE -eq 0) {
        # Rien que la base n'ait deja : la realigner ne perd aucun commit.
        git -C $runtimeDir branch -f $Branch $Base 2>$null
        if ($LASTEXITCODE -eq 0) {
            Write-FeederLog -Level 'INFO' -Text ("{0}: branche perimee {1} realignee {2} -> {3}" -f $GrainId, $Branch, $tip.Substring(0,10), $Base)
            return 'attach'
        }
        Write-FeederLog -Level 'ERROR' -Text ("{0}: realignement de {1} echoue (exit {2})" -f $GrainId, $Branch, $LASTEXITCODE)
        return $null
    }
    # Commits propres : jamais de suppression, archivage reversible
    # (annulation : git branch -m <archive> <branche>).
    $archive = "archive/$Branch-$($tip.Substring(0,10))"
    git -C $runtimeDir branch -m $Branch $archive 2>$null
    if ($LASTEXITCODE -eq 0) {
        Write-FeederLog -Level 'INFO' -Text ("{0}: branche perimee {1} archivee en {2} (commits propres preserves)" -f $GrainId, $Branch, $archive)
        return 'create'
    }
    Write-FeederLog -Level 'ERROR' -Text ("{0}: archivage de {1} echoue (exit {2})" -f $GrainId, $Branch, $LASTEXITCODE)
    return $null
}

# ---------- auto-guerison all-SKIP-stale (deadlock 03/10, annonce c.148) ----------
# Deadlock mesure le 03/10 : recalage refuse sur worktree avec commits propres
# (fail-safe ci-dessus) -> file integralement SKIP -> NOOP a chaque tick jusqu'a
# sweep MANUEL (c.148 : preserver 24 commits via branches -r2/push ff + reset +
# refresh + kick). Ce bloc fait le meme sweep DANS le tick, seulement quand rien
# n'a ete dispatche et que tous les echecs de la derniere passe sont des refus de
# recalage. Preserver AVANT de reseter : branche locale vibe-preserve/<id>-<ts>
# (pousssee best-effort, jamais fatale), stash --include-untracked si worktree
# sale, puis reset --hard origin/main. Aucune destruction sans preuve de
# preservation : si la branche de preservation ne peut pas etre posee, le grain
# reste SKIP (etat actuel) et le sweep rend 0 pour ce grain.
function Invoke-StaleSweep {
    param([object[]]$Grains, [string]$OriginMain)

    # Anti-boucle : si un sweep a deja tourne dans les 6 dernieres heures, ne pas
    # en relancer un -- un sweep qui echoue ne doit pas resetter en boucle. Le
    # stamp fait foi ; en son absence, premier sweep.
    $stampPath = Join-Path $repoRoot 'outputs\vibe\stale-sweep.stamp'
    if (Test-Path $stampPath) {
        $last = Get-Content $stampPath -ErrorAction SilentlyContinue
        $lastDt = [datetime]::MinValue
        if ($last) { [void][datetime]::TryParse("$last", [ref]$lastDt) }
        if (((Get-Date).ToUniversalTime() - $lastDt).TotalHours -lt 6) {
            Write-FeederLog -Level 'WARN' -Text ("sweep stale refuse : dernier sweep il y a moins de 6 h ({0})" -f $last)
            return 0
        }
    }

    $swept = 0
    foreach ($g in $Grains) {
        # Worker vivant sur ce worktree : JAMAIS de stash/reset sous ses pieds.
        # Le grain reste en l'etat, NON compte comme recale (pas de stamp) :
        # nouvelle tentative au tick suivant, le worker sera termine.
        if (Test-GrainWorkerLive -Grain $g) {
            Write-FeederLog -Level 'WARN' -Text ("SWEEP {0}: worker vivant (lock tenu) — grain laisse en l'etat" -f $g.id)
            continue
        }
        if ($g.worktree -and (Test-Path $g.worktree)) {
            $wtHead = (git -C $g.worktree rev-parse HEAD) 2>$null
            $wtHead = "$wtHead".Trim()
            if ($wtHead -notmatch '^[0-9a-f]{40}$') {
                Write-FeederLog -Level 'WARN' -Text ("SWEEP {0}: HEAD du worktree illisible — grain laisse en l'etat" -f $g.id)
                continue
            }
            $ahead = (git -C $g.worktree rev-list --count "$OriginMain..$wtHead") 2>$null
            $ahead = "$ahead".Trim()
            # Fail-closed (review c.5972480466, chemin 2) : un rev-list qui echoue
            # rend $ahead non numerique — l'ancien code le traitait comme zero,
            # sautait la preservation et resetait quand meme. Refuser le grain.
            if ($ahead -notmatch '^\d+$') {
                Write-FeederLog -Level 'ERROR' -Text ("SWEEP {0}: rev-list illisible (ahead='{1}') — reset REFUSE, grain laisse en l'etat" -f $g.id, $ahead)
                continue
            }
            if ([int]$ahead -gt 0) {
                $preserve = "vibe-preserve/{0}-{1}" -f ($g.id -replace '[^A-Za-z0-9._-]', '_'), (Get-Date -Format yyyyMMdd-HHmmss)
                git -C $runtimeDir branch $preserve $wtHead 2>$null
                if ($LASTEXITCODE -ne 0) {
                    Write-FeederLog -Level 'ERROR' -Text ("SWEEP {0}: branche de preservation {1} impossible — reset REFUSE, grain laisse en l'etat" -f $g.id, $preserve)
                    continue
                }
                Write-FeederLog -Level 'INFO' -Text ("SWEEP {0}: {1} commit(s) preserve(s) sur branche locale {2}" -f $g.id, $ahead, $preserve)
                git -C $runtimeDir push origin $preserve 2>$null
                if ($LASTEXITCODE -eq 0) {
                    Write-FeederLog -Level 'INFO' -Text ("SWEEP {0}: branche de preservation poussee ({1})" -f $g.id, $preserve)
                } else {
                    Write-FeederLog -Level 'WARN' -Text ("SWEEP {0}: push de preservation echoue — preservation LOCALE seulement ({1})" -f $g.id, $preserve)
                }
            }
            $dirty = (git -C $g.worktree status --porcelain 2>$null)
            $rcStatus = $LASTEXITCODE
            # Fail-closed (review c.5972480466, chemin 1) : un status qui echoue
            # avec sortie vide lisait le worktree comme PROPRE — rien n'etait
            # stashe et le reset courait quand meme. Refuser le grain, meme
            # garde qu'Update-StaleGrainBase quelques lignes plus haut.
            if ($rcStatus -ne 0) {
                Write-FeederLog -Level 'ERROR' -Text ("SWEEP {0}: git status exit {1} — reset REFUSE, grain laisse en l'etat" -f $g.id, $rcStatus)
                continue
            }
            if ($dirty) {
                git -C $g.worktree stash push --include-untracked -m ("vibe-stale-sweep {0}" -f $g.id) 2>$null
                if ($LASTEXITCODE -eq 0) {
                    Write-FeederLog -Level 'INFO' -Text ("SWEEP {0}: worktree sale — {1} entree(s) stashees" -f $g.id, @($dirty).Count)
                } else {
                    Write-FeederLog -Level 'WARN' -Text ("SWEEP {0}: stash echoue — reset REFUSE, grain laisse en l'etat" -f $g.id)
                    continue
                }
            }
            git -C $g.worktree reset --hard $OriginMain 2>$null
            if ($LASTEXITCODE -ne 0) {
                Write-FeederLog -Level 'WARN' -Text ("SWEEP {0}: reset vers main echoue — grain laisse en l'etat" -f $g.id)
                continue
            }
            Write-FeederLog -Level 'INFO' -Text ("SWEEP {0}: worktree recale sur origin/main" -f $g.id)
        }
        # Grains sans worktree ET base non ancetre : rien a preserver, recalage direct.
        $g.baseSha = $OriginMain
        if (-not $g.PSObject.Properties['wtHead'] -or -not $g.wtHead) { $g | Add-Member -NotePropertyName wtHead -NotePropertyValue $OriginMain -Force } else { $g.wtHead = $OriginMain }
        $swept++
    }

    if ($swept -gt 0) {
        $stampDir = Split-Path $stampPath -Parent
        if (-not (Test-Path $stampDir)) { New-Item -ItemType Directory -Path $stampDir -Force | Out-Null }
        [System.IO.File]::WriteAllText($stampPath, (Get-Date).ToUniversalTime().ToString('o'), (New-Object Text.UTF8Encoding $false))
        Write-FeederLog -Level 'INFO' -Text ("SWEEP: {0} grain(s) recale(s) — re-essai dans le meme tick" -f $swept)
    }
    return $swept
}

# ---------- post via stdio roo-state-manager (pattern Publish-HealthNote) ----------
function Invoke-RsmAppend {
    param([hashtable]$AppendOptions, [int]$TimeoutSec = 150)
    if (-not (Test-Path $wrapperPath)) {
        Write-FeederLog -Level 'ERROR' -Text "wrapper absent: $wrapperPath"
        return $false
    }
    $appendReq = @{ jsonrpc = '2.0'; id = 3; method = 'tools/call'
        params = @{ name = 'roosync_dashboard'; arguments = $AppendOptions } } | ConvertTo-Json -Depth 6 -Compress

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = 'node'
    $psi.Arguments = "`"$wrapperPath`""
    $psi.WorkingDirectory = $repoRoot
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $false

    $proc = $null
    try {
        $proc = [System.Diagnostics.Process]::Start($psi)
        $proc.StandardInput.WriteLine('{"jsonrpc":"2.0","method":"initialize","id":1,"params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"vibe-feeder","version":"1.0"}}}')
        $proc.StandardInput.WriteLine('{"jsonrpc":"2.0","method":"notifications/initialized"}')
        $proc.StandardInput.WriteLine($appendReq)
        $proc.StandardInput.Flush()
        # stdin reste OUVERT (sinon le wrapper tue le serveur avant la reponse append)

        $deadline = (Get-Date).AddSeconds($TimeoutSec)
        $found = $false
        $readTask = $proc.StandardOutput.ReadLineAsync()
        while ((Get-Date) -lt $deadline) {
            if (-not $readTask.Wait(1000)) { continue }
            $line = $readTask.Result
            if ($null -eq $line) { break }
            if ($line -match '"id"\s*:\s*3') {
                # Succes = JSON-RPC "result" sans "error" ET sans MCP isError.
                # Un rejet de schema arrive en "error" JSON-RPC (code -32603), pas en isError.
                $found = $false
                $parsed = $null
                try { $parsed = $line | ConvertFrom-Json } catch { }
                if ($parsed -and -not $parsed.error -and $parsed.result) {
                    # 3 jambes : pas d'error JSON-RPC, pas d'isError MCP,
                    # ET le texte de la reponse porte "success": true
                    # (GDrive inaccessible rend success:false SANS isError — mesure 08/09).
                    $txt = ''
                    if ($parsed.result.content) { $txt = ($parsed.result.content | ForEach-Object { $_.text }) -join '' }
                    $found = (-not $parsed.result.isError) -and ($txt -match '"success"\s*:\s*true')
                }
                Write-FeederLog -Level 'INFO' -Text ("reponse append: " + $line.Substring(0, [Math]::Min(400, $line.Length)))
                break
            }
            $readTask = $proc.StandardOutput.ReadLineAsync()
        }
        return $found
    } catch {
        Write-FeederLog -Level 'ERROR' -Text "post stdio erreur: $($_.Exception.Message)"
        return $false
    } finally {
        if ($proc -and -not $proc.HasExited) { try { $proc.Kill() } catch { } }
        if ($proc) { $proc.Dispose() }
    }
}

# ---------- verification par relecture (maillon 3, mesure 13/09) ----------
# Un append qui epuise son timeout a PU etre livre : WRITE-FIRST ecrit le
# message sur disque AVANT la condensation, et la condensation peut durer
# 132 s (mesure 13/09 09:31Z : append 146 s totales dont ecriture 7,5 s).
# La non-livraison n'est donc prouvee que par la RELECTURE — la meme
# medecine que la regle intercom impose aux agents. Sans elle, un dispatch
# livre etait enregistre ECHOUE (13/09 08:57:54Z timeout 151 s alors que le
# message etait sur le dashboard a 08:56:10Z) : repli local heurtant le lock
# du run parti de CE message (exit 75), puis grain garde en file et
# re-dispatche au tick suivant = run double paye sur le budget Vibe.
# Le marqueur est l'ID du message ($noteId : machine + grain + minute), PAS
# le contenu : un grain garde apres exit 75 est re-poste au tick suivant avec
# un contenu byte-identique — matcher sur le contenu confondrait le message
# du tick precedent avec celui-ci (faux positif = grain consomme sans run).
function Test-WakeDelivered {
    param([string]$Marker, [string]$Workspace = 'CoursIA', [int]$TimeoutSec = 60)
    if (-not $Marker -or -not (Test-Path $wrapperPath)) { return $false }
    $readReq = @{ jsonrpc = '2.0'; id = 7; method = 'tools/call'
        params = @{ name = 'roosync_dashboard'; arguments = @{
            action = 'read'; type = 'workspace'; workspace = $Workspace
            section = 'intercom'; intercomLimit = 12; maxChars = 0 } } } | ConvertTo-Json -Depth 6 -Compress

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = 'node'
    $psi.Arguments = "`"$wrapperPath`""
    $psi.WorkingDirectory = $repoRoot
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $false

    $proc = $null
    try {
        $proc = [System.Diagnostics.Process]::Start($psi)
        $proc.StandardInput.WriteLine('{"jsonrpc":"2.0","method":"initialize","id":1,"params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"vibe-feeder","version":"1.0"}}}')
        $proc.StandardInput.WriteLine('{"jsonrpc":"2.0","method":"notifications/initialized"}')
        $proc.StandardInput.WriteLine($readReq)
        $proc.StandardInput.Flush()

        $deadline = (Get-Date).AddSeconds($TimeoutSec)
        $readTask = $proc.StandardOutput.ReadLineAsync()
        while ((Get-Date) -lt $deadline) {
            if (-not $readTask.Wait(1000)) { continue }
            $line = $readTask.Result
            if ($null -eq $line) { break }
            if ($line -match '"id"\s*:\s*7') {
                if ($line.Contains($Marker)) {
                    Write-FeederLog -Level 'INFO' -Text ("relecture intercom: marqueur retrouve (message livre)")
                    return $true
                }
                Write-FeederLog -Level 'INFO' -Text ("relecture intercom: marqueur ABSENT (reponse lue, message non livre)")
                return $false
            }
            $readTask = $proc.StandardOutput.ReadLineAsync()
        }
        # Read sans reponse dans le delai : store injoignable — indetermine,
        # rendu comme non-livre (le repli local reste le filet de securite).
        return $false
    } catch {
        Write-FeederLog -Level 'ERROR' -Text "relecture stdio erreur: $($_.Exception.Message)"
        return $false
    } finally {
        if ($proc -and -not $proc.HasExited) { try { $proc.Kill() } catch { } }
        if ($proc) { $proc.Dispose() }
    }
}

# ---------- re-mesure de la file (organe refresh-vibe-queue.py, #3609) ----------
# Appele quand la file est vide ou integralement SKIP : re-scan du corpus a
# l'origin/main courant (l'organe fait son propre fetch) + re-decoupe aux
# dimensions du contrat. C'est ce qui rend la lane intarissable : sans lui,
# chaque epuisement ou peremption de file attendait un re-seed manuel.
# Un appel max par tick (pas de boucle), echec non fatal : NOOP ordinaire.
function Invoke-QueueRefresh {
    $organ = Join-Path $repoRoot 'scripts\scheduling\refresh-vibe-queue.py'
    if (-not (Test-Path $organ)) {
        Write-FeederLog -Level 'ERROR' -Text ("organe de re-mesure absent: {0}" -f $organ)
        return $false
    }
    if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
        Write-FeederLog -Level 'ERROR' -Text "python introuvable — re-mesure impossible"
        return $false
    }
    Write-FeederLog -Level 'INFO' -Text "re-mesure de la file via refresh-vibe-queue.py (scan corpus ~60 s)"
    $out = & python $organ --queue $QueuePath 2>&1
    $rc = $LASTEXITCODE
    foreach ($ln in (@($out) | Select-Object -Last 10)) {
        if ($ln) { Write-FeederLog -Level 'INFO' -Text ("organ: {0}" -f $ln) }
    }
    if ($rc -ne 0) {
        Write-FeederLog -Level 'ERROR' -Text ("organ exit {0} — file non rafraichie" -f $rc)
        return $false
    }
    return $true
}

# ---------- garde d'atterrissage (organe vibe_landing.py, #5541) ----------
# Mesure 07/12 -> 19/12 : un grain dispatche par heure, aucune PR de relais
# ouverte dans CoursIA — rien ne transformait le checkpoint d'un run en PR.
# L'organe tient un registre par grain et le mene a une PR ou a un verdict
# consigne. Le feeder : (1) lance `land` en detache a chaque tick ; (2) ne
# dispatche pas tant que des grains livrables restent sans PR (gate --wip,
# exit 4) ; (3) ne dispatche pas un grain dont la campagne est refusee
# (exit 3) ni un grain qui porte encore du travail non livre (exit 5, un
# re-dispatch remettrait son worktree a zero). Organe absent ou en echec =
# aucun dispatch : un run paye sans garantie d'atterrissage est le defaut
# corrige ici. Retour arriere : -NoLandingGate.
$landingOrgan = Join-Path $scriptDir 'vibe_landing.py'
function Get-LandingPython {
    foreach ($n in 'python', 'python3') {
        $c = Get-Command $n -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($c) { return $c.Source }
    }
    return $null
}
function Invoke-LandingGate {
    param([string[]]$GateArgs)
    $py = Get-LandingPython
    if (-not $py -or -not (Test-Path $landingOrgan)) {
        Write-FeederLog -Level 'ERROR' -Text ("garde d'atterrissage indisponible (python: {0}, organe present: {1})" -f $py, (Test-Path $landingOrgan))
        return 1
    }
    $out = & $py $landingOrgan gate @GateArgs 2>&1
    $rc = $LASTEXITCODE
    foreach ($ln in (@($out) | Select-Object -Last 5)) {
        if ($ln) { Write-FeederLog -Level 'INFO' -Text ("landing: {0}" -f $ln) }
    }
    return $rc
}
function Start-LandingPass {
    $py = Get-LandingPython
    if (-not $py -or -not (Test-Path $landingOrgan)) {
        Write-FeederLog -Level 'ERROR' -Text ("passe land non lancee : python ({0}) ou organe absent" -f $py)
        return
    }
    if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
    $landLog = Join-Path $logDir ("vibe-landing-{0}.log" -f (Get-Date -Format yyyyMMdd))
    # Detache : une passe land relaie et ouvre des PR (jusqu'a 50 min) ; le
    # verrou de l'organe (relay/landing.lock) rend un second lancement inerte.
    $landArgs = @{ FilePath = $py; ArgumentList = @("`"$landingOrgan`"", 'land', '--log', "`"$landLog`"") }
    if ($env:OS -eq 'Windows_NT') { $landArgs.WindowStyle = 'Hidden' }
    try {
        Start-Process @landArgs | Out-Null
        Write-FeederLog -Level 'INFO' -Text ("passe land DETACHEE lancee (journal {0})" -f $landLog)
    } catch {
        Write-FeederLog -Level 'WARN' -Text ("passe land non lancee ({0})" -f $_.Exception.Message)
    }
}

# ---------- main ----------
# #5541 (gestes ai-01 du 29/12) : la PREMIERE ligne du tick porte le compte
# N/40 — l'operateur voit le stock d'arbres de grain avant toute autre chose.
# Le census est fait ICI, une fois par tick, et passe a la garde du plafond :
# deux censes par tick (celui d'ouverture et celui de chaque creation) ne
# mesurent pas le meme instant, et le compte affiche pourrait ne pas etre celui
# applique.
$ceilingOpenCensus = $null
$ceilingRefDate = Get-CeilingReferenceDate
if ($null -ne $ceilingRefDate) {
    try {
        $ceilingOpenCensus = Get-GrainTreeCensus -LedgerPath $grainLedgerPath -From $ceilingRefDate -Max $MaxGrainTrees
    } catch {
        $ceilingOpenCensus = $null
    }
}
$ceilingCountText = if ($null -ne $ceilingOpenCensus -and $ceilingOpenCensus.State -ne 'blind') {
    "{0}/{1}" -f $ceilingOpenCensus.Count, $ceilingOpenCensus.Max
} else {
    "?/{0}" -f $MaxGrainTrees
}
Write-FeederLog -Level 'INFO' -Text ("Vibe-Feeder tick (DryRun=$DryRun) — plafond de stock : {0} arbre(s) de grain" -f $ceilingCountText)

# Passe land a CHAQUE tick, avant toute garde de dispatch : l'atterrissage des
# runs passes ne depend pas de la place libre pour un run neuf.
if ($NoLandingGate) {
    Write-FeederLog -Level 'WARN' -Text "garde d'atterrissage DESACTIVEE (-NoLandingGate) : ni passe land, ni gate"
} elseif (-not $DryRun) {
    Start-LandingPass
}

# Burst 3-workers : la saturation se lit sur les locks par-grain VIVANTS. La
# fenetre 2 min (Test-RunInFlight) ne s'applique qu'en regime mono (0 vivant) —
# en burst elle NOOPerait perpetuellement (un run finit toujours dans les
# 7 dernieres minutes) etranglant la cadence a 1 worker.
# Regime octobre (decision user 01/10 via ai-01:CoursIA, forfait 255 EUR/mois
# a rythme lineaire ~8,2 EUR/j, jamais de rafale) : MONO-dispatch par defaut —
# $MaxParallel vit dans le param block (defaut 1). Le burst 3-workers reste
# atteignable par -MaxParallel 3, a ne re-activer que sur mandat explicite.
$vivants = Get-LiveWorkerCount
if ($vivants -ge $MaxParallel) {
    Write-FeederLog -Level 'INFO' -Text ("NOOP: {0} worker(s) Vibe vivants (budget parallele sature)" -f $vivants)
    exit 0
}
$Budget = $MaxParallel - $vivants
$dispatched = 0
# Garde run-in-flight REACTIVEE post-burst (30/09 soir — budget epuise 14:14Z,
# retour cadence PT10M/PT15M) : elle ne s'applique qu'en regime mono
# ($vivants -eq 0), condition posee pendant le burst 30/09 (mandat user
# 207 EUR < 1 j) ou elle tuait des ticks a budget PLEIN (mesure 23:08:34Z :
# 0 vivant, 3 grains prets, NOOP parce qu'un run venait de finir — a cadence
# PT3M avec des runs ~100 s, vivants=0 arrive a presque chaque tick).
# Etages : anti-double-run = lock par-grain cote worker (#3942) ; plafond de
# parallelisme = budget vivants cote feeder ; cette fenetre 2 min = anti-rebond
# listener (cf. Test-RunInFlight l.94).
if ($vivants -eq 0 -and (Test-RunInFlight)) {
    Write-FeederLog -Level 'INFO' -Text "NOOP: run Vibe en vol ou termine dans les 2 min (regime mono)"
    exit 0
}
Write-FeederLog -Level 'INFO' -Text ("burst: {0} vivant(s), budget dispatch {1} grain(s) ce tick" -f $vivants, $Budget)

# Garde WIP : des grains livrables sans PR depuis plus de 2 h (politique
# coordinateur ai-01:CoursIA 19/12) = on livre avant de payer un run neuf.
if (-not $NoLandingGate) {
    $wipRc = Invoke-LandingGate -GateArgs @('--wip')
    if ($wipRc -eq 4) {
        Write-FeederLog -Level 'INFO' -Text "NOOP: grains livrables sans PR (gate --wip) — la passe land les livre avant tout dispatch"
        exit 0
    }
    if ($wipRc -ne 0) {
        Write-FeederLog -Level 'ERROR' -Text ("garde WIP en echec (exit {0}) — aucun dispatch sans organe d'atterrissage" -f $wipRc)
        exit 1
    }
}
# Verdicts de la garde par grain, valables pour ce tick : une campagne refusee
# ne coute qu'un appel, quel que soit le nombre de ses grains en file.
$refusedIssues = @{}
$gateVerdicts = @{}

# Trois passes max : passe 1 = file telle quelle ; si elle est vide ou
# integralement SKIP, passe 2 = re-mesure par l'organe puis nouvelle tentative ;
# passe 3 (auto-guerison, deadlock 03/10) = UNIQUEMENT si la passe 2 s'est
# terminee sans dispatch et avec des refus de recalage (all-SKIP-stale) : sweep
# preserver+recaler des grains refuses, puis re-essai. DryRun ne declenche NI la
# re-mesure NI le sweep (tous deux ecrivent).
$staleRefused = @()
# Memoire de rotation chargee une fois par tick. Les mutations de tete de
# boucle (prune d'anciennete, reset d'empreinte) ne sont PAS persistees : ce
# sont des fonctions pures des entrees persistees (etat + payload du grain) —
# un tick suivant les recalcule a l'identique. Seul le chemin de dispatch
# ecrit (immediatement, avant l'exit 0 de budget possible).
$cooldownEnabled = ($CooldownAfterN -ge 1 -and $CooldownHours -ge 1)
$cooldownState = $null
if ($cooldownEnabled) { $cooldownState = Read-CooldownState }
# Plafond de stock (#5541) : mesure AVANT la boucle de dispatch. Au plafond,
# aucune creation -- et le tick ne paie pas la garde d'atterrissage d'un grain
# qu'il ne peut pas creer. La liste des grains fusionnes est au journal (voir
# Test-GrainTreeCeiling). Registre illisible = plafond aveugle = tick arrete.
$capState = Test-GrainTreeCeiling -GrainId 'tick' -Census $ceilingOpenCensus
if ($capState -eq 'blind') {
    Write-FeederLog -Level 'ERROR' -Text "plafond de stock aveugle — tick arrete, aucune creation tant que le registre des grains n'est pas lisible"
    exit 1
}
if ($capState -eq 'at-cap') {
    # Au plafond, le tick ne s'arrete PAS : un grain dont l'arbre existe deja
    # ne cree rien et peut faire BAISSER le stock (sa PR part, son arbre part
    # au recyclage). Seuls les grains sans arbre sont ajournes -- et ils sont
    # ajournes SANS payer leur garde d'atterrissage (voir la boucle).
    Write-FeederLog -Level 'INFO' -Text ("NOOP: plafond de stock atteint (plafond {0}) — aucune CREATION ; les grains dont l'arbre existe restent jouables, les autres attendent" -f $MaxGrainTrees)
}
$queueReread = $false
for ($pass = 1; $pass -le 3; $pass++) {
    if ($pass -eq 2) {
        if ($DryRun) { break }
        if ($capState -eq 'at-cap') {
            # #5541 (geste ai-01 du 29/12) : au plafond, la re-mesure de la file
            # n'est PAS relancee — elle re-decoupe le corpus (~60 s) et n'abaisserait
            # pas le compte d'arbres : au plafond, aucune creation. La passe 3
            # (auto-guerison) reste possible : elle ne cree pas d'arbre non plus.
            Write-FeederLog -Level 'INFO' -Text "re-mesure de la file SKIPPEE — plafond de stock atteint : la re-mesure ne cree aucun arbre et ne fait pas baisser le compte"
            # La file n'a PAS ete reecrite : les refus de la passe 1 ne sont pas
            # perimes, ils restent pour la passe 3.
        } else {
            if (-not (Invoke-QueueRefresh)) { break }
            # La re-mesure a reecrit la file : les refus de la passe 1 parlent
            # d'objets peut-etre disparus — seul compte ce que la DERNIERE passe
            # mesure refuse.
            $staleRefused = @()
        }
    }
    if ($pass -eq 3) {
        if ($DryRun) { break }
        if ($dispatched -gt 0 -or $staleRefused.Count -eq 0) { break }
        # C2 (review #3518) : jamais de relecture de origin/main AVANT le fetch
        # de la passe. La passe 3 n'est atteinte que si la passe precedente a
        # itere des grains (refus de recalage), donc $originMain -- lu par
        # grain APRES le fetch de cette passe -- est forcement defini et de la
        # fraicheur de CE tick. On le REUTILISE, on ne relit pas avant un fetch.
        $originMainSweep = $originMain
        if ($originMainSweep -notmatch '^[0-9a-f]{40}$') {
            Write-FeederLog -Level 'WARN' -Text "SWEEP refuse : origin/main illisible"
            break
        }
        $sweptCount = Invoke-StaleSweep -Grains $staleRefused -OriginMain $originMainSweep
        if ($sweptCount -lt 1) { break }
        # Le sweep a recale les objets grain EN MEMOIRE (references partagees
        # avec $q.grains de la passe precedente) mais pas la file sur disque :
        # l'ecrire ici, sinon le corps de passe ci-dessous relit les VIEUX
        # baseSha et re-SKIPpe exactement ce que le sweep vient de recaler.
        Write-Queue -Queue $q
    }

    $q = Read-Queue
    $grains = $null
    if ($q) { $grains = @($q.grains) }
    if (-not $grains -or $grains.Count -eq 0) {
        if ($pass -eq 1 -and -not $DryRun) {
            Write-FeederLog -Level 'INFO' -Text "file vide — re-mesure par l'organe avant abandon"
            continue
        }
        break
    }

    # Sans fetch, la garde fraicheur compare au ref local tel que le dernier
    # processus l'a laisse : un merge distant passe inapercu jusqu'au prochain
    # fetch etranger, et le grain part sur base perime (review #3518 C2).
    git -C $runtimeDir fetch origin main 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-FeederLog -Level 'WARN' -Text "fetch origin/main echoue — garde fraicheur sur ref local possiblement perime"
    }

    foreach ($g in $grains) {
        # Cooldown gisements : branchement AVANT tout effet de bord (eviction,
        # recalage, worktree) — un grain en cooldown ne coute rien, meme pas
        # une lecture git. Le grain RESTE en file (l'organe re-seme de toute
        # facon au refresh suivant) ; seul le dispatch payant est retenu.
        $cd = $null
        if ($cooldownState -and $cooldownState.grains.ContainsKey($g.id)) { $cd = $cooldownState.grains[$g.id] }
        if ($null -ne $cd) {
            $nowCd = (Get-Date).ToUniversalTime()
            # Horizon memoire = la duree du cooldown elle-meme : apres avoir
            # purge sa penalite, un gisement repart d'un historique neuf (une
            # sonde par fenetre, pas un bannissement perpetuel).
            $recentDispatches = @()
            foreach ($d in @($cd.dispatches)) {
                $ddt = ConvertTo-UtcDateTime $d
                if ($ddt -gt [datetime]::MinValue -and ($nowCd - $ddt).TotalHours -lt $CooldownHours) { $recentDispatches += $d }
            }
            if ($recentDispatches.Count -ne @($cd.dispatches).Count) { $cd.dispatches = $recentDispatches }
            $cdFp = Get-GrainFingerprint -Grain $g
            if ("$($cd.fingerprint)" -ne $cdFp) {
                Write-FeederLog -Level 'INFO' -Text ("COOLDOWN {0}: empreinte changee (progres des findings) — compteur remis a zero" -f $g.id)
                $cd.fingerprint = $cdFp
                $cd.dispatches = @()
                $cd.cooldownUntil = $null
            } elseif ($cd.cooldownUntil) {
                $cuDt = ConvertTo-UtcDateTime $cd.cooldownUntil
                if ($cuDt -gt [datetime]::MinValue -and $nowCd -lt $cuDt) {
                    Write-FeederLog -Level 'INFO' -Text ("SKIP {0}: cooldown actif jusqu'a {1}Z (relances sans progres de findings)" -f $g.id, $cuDt.ToString('yyyy-MM-ddTHH:mm:ss'))
                    continue
                }
            }
        }
        # Plafond de stock (#5541, review ai-01 du 29/12) : au plafond, un grain
        # dont l'arbre N'EXISTE PAS ne peut pas etre cree -- il est ajourne ICI,
        # avant la garde d'atterrissage, pour ne pas payer son gate. Un grain
        # dont l'arbre EXISTE n'a rien a creer : il continue (c'est ainsi que le
        # stock baisse quand sa PR part).
        if ($capState -eq 'at-cap' -and $g.worktree -and -not (Test-Path -LiteralPath $g.worktree)) {
            Write-FeederLog -Level 'INFO' -Text ("SKIP {0}: plafond de stock atteint — l'arbre n'existe pas, creation ajournee (le grain reste en file)" -f $g.id)
            continue
        }
        # Garde d'atterrissage par grain, AVANT tout effet de bord : un grain
        # dont le worktree porte encore un checkpoint non livre ne doit ni
        # etre recale ni passer au balayage de la passe 3 (qui mettrait son
        # travail de cote, hors de vue de l'organe).
        if (-not $NoLandingGate) {
            $gIssue = "$($g.issue)"
            if ($gIssue -and $refusedIssues.ContainsKey($gIssue)) {
                continue
            }
            if (-not $gateVerdicts.ContainsKey($g.id)) {
                $gateVerdicts[$g.id] = Invoke-LandingGate -GateArgs @($g.id, '--queue', $QueuePath)
            }
            $gRc = $gateVerdicts[$g.id]
            if ($gRc -eq 3) {
                $refusedIssues[$gIssue] = $true
                Write-FeederLog -Level 'INFO' -Text ("SKIP {0}: campagne #{1} refusee (garde d'atterrissage) — ses grains sont sautes ce tick" -f $g.id, $gIssue)
                continue
            }
            if ($gRc -eq 5) {
                Write-FeederLog -Level 'INFO' -Text ("SKIP {0}: travail non livre ou refus de chemin (garde d'atterrissage)" -f $g.id)
                continue
            }
            if ($gRc -ne 0) {
                Write-FeederLog -Level 'ERROR' -Text ("garde d'atterrissage en echec sur {0} (exit {1}) — tick arrete, aucun dispatch" -f $g.id, $gRc)
                exit 1
            }
        }
        # Discriminant de generation (#3755) : si le grain porte un wtHead
        # enregistre par l'organe de re-mesure et que la tete reelle du
        # worktree en a diverge, le worktree a ete reutilise pour une
        # generation ulterieure — ce grain est un NOM reutilise, pas la
        # generation que la file pretend. Eviction SANS gh, SANS Python :
        # deux lectures git locales, pas une seule hypothese sur main.
        # Le grain du tour courant est immediatement retire de la file
        # (Write-Queue avec le grain filtre) et le tick passe au suivant,
        # sans poster.
        if ($g.PSObject.Properties['wtHead'] -and $g.wtHead -and $g.worktree -and (Test-Path $g.worktree)) {
            $currentHead = (git -C $g.worktree rev-parse HEAD) 2>$null
            $currentHead = "$currentHead".Trim()
            if ($currentHead -and $currentHead -ne $g.wtHead) {
                Write-FeederLog -Level 'INFO' -Text ("EVICT {0}: worktree HEAD {1} != wtHead enregistre {2} (generation obsolete, worktree reutilise)" -f $g.id, $currentHead.Substring(0,[Math]::Min(12,$currentHead.Length)), $g.wtHead.Substring(0,[Math]::Min(12,$g.wtHead.Length)))
                $remaining = @($grains | Where-Object { $_.id -ne $g.id })
                $outObj = [ordered]@{ _comment = $q._comment; grains = $remaining }
                Write-Queue -Queue $outObj
                # La file EN MEMOIRE doit suivre la file sur disque. Sans ce
                # recalage, la premiere re-ecriture ulterieure de la passe
                # ressuscite le grain evince : Update-StaleGrainBase ecrit $q
                # ENTIER (grain evince compris), et la consommation post filtre
                # $grains -- soit exactement le rejeu du grain livre que cette
                # eviction existe pour fermer (review #3756 M2). Le foreach
                # itere sur une copie prise au depart : le mettre a jour n'affecte
                # pas les grains restants a visiter.
                $grains = $remaining
                $q.grains = $remaining
                Write-FeederLog -Level 'INFO' -Text ("file mise a jour (eviction wtHead): {0} grain(s) restant(s)" -f $remaining.Count)
                continue
            }
        }
        # base fraiche ? (le worktree ne doit pas partir d'un main perime)
        $originMain = (git -C $runtimeDir rev-parse origin/main) 2>$null
        if ($originMain -match '^[0-9a-f]{40}$' -and $originMain -ne $g.baseSha) {
            if (-not (Update-StaleGrainBase -Grain $g -OriginMain $originMain)) {
                Write-FeederLog -Level 'INFO' -Text ("SKIP {0}: baseSha perime ({1} != main {2})" -f $g.id, $g.baseSha, $originMain)
                $staleRefused += $g
                continue
            }
        }
        if (-not (Prepare-Worktree -Grain $g)) {
            if ($script:DiskGuard -eq 'blind') {
                Write-FeederLog -Level 'ERROR' -Text ("{0}: garde d'espace aveugle — tick arrete, aucune creation tant que le libre n'est pas lisible" -f $g.id)
                exit 1
            }
            if ($script:TreeCeiling -eq 'blind') {
                Write-FeederLog -Level 'ERROR' -Text ("{0}: plafond de stock aveugle — tick arrete, aucune creation tant que le registre des grains n'est pas lisible" -f $g.id)
                exit 1
            }
            if ($script:TreeCeiling -eq 'at-cap') {
                # Plafond atteint en cours de tick (un arbre cree plus tot) : ce
                # grain ne peut pas etre cree — il est AJOURNE, pas fatal : les
                # grains suivants dont l'arbre existe doivent encore pouvoir
                # partir (ils ne creent rien et font baisser le stock).
                Write-FeederLog -Level 'INFO' -Text ("NOOP: plafond de stock atteint sur {0} — grain ajourne (le grain reste en file)" -f $g.id)
                continue
            }
            Write-FeederLog -Level 'INFO' -Text ("SKIP {0}: worktree non preparable (voir log)" -f $g.id)
            continue
        }
        $payload = $g.payload
        if ($DryRun) {
            Write-FeederLog -Level 'INFO' -Text ("[DRY-RUN] grain pret: {0} — payload {1} chars, worktree {2} (non poste)" -f $g.id, $payload.Length, $g.worktree)
            Write-Host "----- PAYLOAD -----"
            Write-Host $payload
            Write-Host "-------------------"
            exit 0
        }
        $noteId = "vibe-feeder-$env:COMPUTERNAME-$($g.id)-$(Get-Date -Format yyyyMMddHHmm)"
        # Burst 30/09 leviers 2+3 (mandat user 207 EUR/255 EUR < 1 j).
        # Levier 2 : tag NON ROUTABLE [VIBE-DISPATCH] — le listener (cooldown
        # 5 min, eleve, non redemarrable sans elevation) etalait les spawns a
        # ~12/h ; le spawn devient LOCAL systematique, le dashboard ne sert
        # plus qu'a la visibilite.
        # Levier 3 : SPAWN AVANT POST. La schtask feeder est mono-instance
        # (IgnoreNew) : la DUREE du tick gate le debit de dispatch, or le post
        # dashboard coute 50-150 s de latence GDrive (timeout 151 s mesure ce
        # soir sur f7). Le spawn passe devant ; le post visibilite prend un cap
        # 20 s et n'est JAMAIS fatal — a l'expiration, seule la visibilite
        # dashboard du grain est perdue : le worker tourne deja, le worktree
        # reste relayable par le shepherd. Le payload fichier garde le tag
        # [WAKE-VIBE] interne attendu par le driver.
        # Garde anti-double : lock par-grain (#3942) + budget 3-vivants.
        # Bug corrige au passage : l'ancienne branche « post livre malgre
        # timeout » consommait le grain SANS spawner (elle supposait le pickup
        # listener — faux depuis que le tag est non routable) = grain perdu.
        # REVERSIBLE : restaurer l'ordre post-then-spawn, tags WAKE-VIBE,
        # content [WAKE-VIBE], TimeoutSec $TimeoutSec et la relecture
        # write-first (cf. git history de ce bloc, commentaires 13/09).
        $payloadFile = Join-Path $env:TEMP ("vibe-feeder-payload-{0}.json" -f $g.id)
        $payloadObj = [pscustomobject]@{
            timestamp = (Get-Date).ToUniversalTime().ToString('o')
            author    = [pscustomobject]@{ machineId = $env:COMPUTERNAME }
            content   = "[WAKE-VIBE] $payload"
        }
        [IO.File]::WriteAllText($payloadFile, ($payloadObj | ConvertTo-Json -Depth 4 -Compress), (New-Object Text.UTF8Encoding($false)))
        $vibeWorkerScript = Join-Path $repoRoot 'scripts\scheduling\start-vibe-worker.ps1'
        $vibeProfile = Join-Path $repoRoot 'scripts\scheduling\vibe-profiles\coursia.json'
        $psHost = if (Get-Command pwsh -ErrorAction SilentlyContinue) { 'pwsh' } else { 'powershell' }
        # -WindowStyle est Windows-ONLY : sous pwsh/Linux, Start-Process REJETTE
        # le parametre (exception) -> catch -> exit 1. C'est exactement les 3
        # FAIL du harnais sweep en CI (enfant exit 1, pas de ligne DETACHE,
        # g-S non consomme) : le harnais execute le feeder en mode REEL, chemin
        # jamais couvert par CI auparavant (eviction s'arrete en DryRun).
        # $env:OS marche en 5.1 comme en 7 ($IsWindows est absent du
        # powershell.exe 5.1 de production).
        $spawnArgs = @{
            FilePath = $psHost
            ArgumentList = @(
                '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $vibeWorkerScript,
                '-ConfigPath', $vibeProfile, '-MessagePayloadFile', $payloadFile
            )
        }
        if ($env:OS -eq 'Windows_NT') { $spawnArgs.WindowStyle = 'Hidden' }
        $spawnLaunched = $true
        try {
            Start-Process @spawnArgs | Out-Null
            Write-FeederLog -Level 'INFO' -Text ("worker local DETACHE lance sur grain {0}" -f $g.id)
        } catch {
            $spawnLaunched = $false
            Write-FeederLog -Level 'ERROR' -Text ("spawn local echoue ({0}) — grain conserve en file, tick arrete" -f $_.Exception.Message)
        }
        if (-not $spawnLaunched) { exit 1 }
        # Consommer le grain des maintenant : le worker tourne, un re-dispatch
        # au tick suivant ne ferait que se heurter au lock par-grain (exit 75).
        # Resynchroniser la file EN MEMOIRE (garde de l'EVICT, review #3756
        # M2) : sans elle, le consume suivant du meme tick RESSUSCITE ce grain
        # sur disque ($grains le contient encore). Mesure live 29/09 : budget
        # 3, deux consumes successifs affichent 205 -> 205.
        $remaining = @($grains | Where-Object { $_.id -ne $g.id })
        $outObj = [ordered]@{ _comment = $q._comment; grains = $remaining }
        try {
            Write-Queue -Queue $outObj
        } catch {
            if ("$($_.Exception.Message)" -notlike 'QUEUE_CHANGED*') { throw }
            # Another writer published since our read (#4946). The worker is
            # already running, so the grain must still leave the queue: re-read
            # the new queue and consume from it rather than overwrite it. A
            # second concurrent change throws and ends the tick.
            $fresh = Read-Queue
            if (-not $fresh) {
                Write-FeederLog -Level 'ERROR' -Text ("grain {0} lance mais la file relue est illisible — consommation non ecrite, tick arrete" -f $g.id)
                exit 1
            }
            $remaining = @(@($fresh.grains) | Where-Object { $_.id -ne $g.id })
            $q = $fresh
            $outObj = [ordered]@{ _comment = $q._comment; grains = $remaining }
            Write-Queue -Queue $outObj
            $queueReread = $true
            Write-FeederLog -Level 'INFO' -Text ("file relue apres QUEUE_CHANGED : grain {0} consomme sur la nouvelle file, fin du tick apres ce dispatch" -f $g.id)
        }
        $grains = $remaining
        $q.grains = $remaining
        Write-FeederLog -Level 'INFO' -Text ("file mise a jour: {0} grain(s) restant(s)" -f $remaining.Count)
        # Enregistrement cooldown : la relance payee vient d'avoir lieu (spawn
        # reussi). Compteur + armement le cas echeant — l'ecrit d'etat suit
        # immediatement, avant l'exit 0 de budget possible deux lignes plus bas.
        if ($cooldownState) {
            if ($null -eq $cd) {
                $cd = [pscustomobject]@{ fingerprint = (Get-GrainFingerprint -Grain $g); dispatches = @(); cooldownUntil = $null }
                $cooldownState.grains[$g.id] = $cd
            }
            $cd.dispatches = @(@($cd.dispatches) + (Get-Date).ToUniversalTime().ToString('o'))
            if (@($cd.dispatches).Count -ge $CooldownAfterN) {
                $cd.cooldownUntil = (Get-Date).ToUniversalTime().AddHours($CooldownHours).ToString('o')
                Write-FeederLog -Level 'INFO' -Text ("COOLDOWN {0}: {1} relance(s) sans progres — sortie de rotation jusqu'a {2}" -f $g.id, @($cd.dispatches).Count, $cd.cooldownUntil)
            }
            Write-CooldownState -State $cooldownState
        }
        # Visibilite seule, cap 20 s, jamais fatal (levier 3). Le messageId
        # horodate fait la dedup cote dashboard (review #3518 C1).
        # Switch OFF par defaut (review ai-01 08:57Z sur #3953) : le post
        # [VIBE-DISPATCH] a ecrit la tete NUL de workspace-CoursIA le
        # 30/09 06:08:44Z (lecture d'une reservation DriveFS non hydratee
        # puis reecriture). Rester off jusqu'a livraison du correctif RSM
        # (full rewrite depuis PG quand la tete du fichier est illisible).
        # Re-armement : ajouter -PostVisibility a l'appel schtask du feeder.
        if ($PostVisibility) {
            $appendArgs = @{ action = 'append'; type = 'workspace'; workspace = 'CoursIA'; tags = @('INFO', 'vibe-feeder', 'vibe-dispatch'); content = "[VIBE-DISPATCH] $payload"; messageId = $noteId }
            $posted = Invoke-RsmAppend -AppendOptions $appendArgs -TimeoutSec 20
            if ($posted) {
                Write-FeederLog -Level 'INFO' -Text "[VIBE-DISPATCH] poste: grain $($g.id) -> workspace-CoursIA (visibilite seule)"
            } else {
                Write-FeederLog -Level 'WARN' -Text ("post visibilite [VIBE-DISPATCH] echoue (cap 20 s) — grain {0} deja en execution, visibilite perdue, worktree relayable" -f $g.id)
            }
        } else {
            Write-FeederLog -Level 'INFO' -Text ("post visibilite DESACTIVE (-PostVisibility absent, garde #3953 review 08:57Z) — grain {0} en execution, worktree relayable" -f $g.id)
        }
        $dispatched++
        # After a QUEUE_CHANGED re-read, the grains left in this pass come from
        # the stale view: stop here and let the next tick read the new queue.
        if ($dispatched -ge $Budget -or $queueReread) { exit 0 }
        continue
    }

    # Garde d'espace basse : les passes suivantes (re-mesure, balayage) ecrivent
    # la file sans rien pouvoir creer — le tick s'arrete ici.
    if ($script:DiskGuard -eq 'low') {
        Write-FeederLog -Level 'INFO' -Text ("NOOP: creation refusee par la garde d'espace (< {0} Gio libres) — pas de re-mesure sur ce tick" -f $MinFreeGiB)
        exit 0
    }
    # Passe epuisee sans grain passable : la passe suivante (s'il y en a une)
    # re-mesure ; sortir de la boucle = NOOP definitif du tick.
}

Write-FeederLog -Level 'INFO' -Text "NOOP: aucun grain passable (file vide, tous SKIP, ou re-mesure sans grain)"
exit 0
