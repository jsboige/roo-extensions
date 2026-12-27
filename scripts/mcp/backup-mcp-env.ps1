<#
.SYNOPSIS
    Backup du .env du MCP roo-state-manager vers un emplacement LOCAL hors-git
    (bootstrap-safe) + copie offsite best-effort sur le shared-state GDrive.

.DESCRIPTION
    Remediation #2772 (incident web1 : .env supprime par un agent -> MCP DOWN 28h).

    Le .env vit dans le working-tree git du submodule (mcps/internal/...) donc il est
    expose a `git clean`, suppression de worktree et reset de submodule. Ce script en
    conserve une copie a un chemin machine-independant HORS de tout repo git :

        %USERPROFILE%\.roo-state-manager\.env            (backup primaire, source de restore)
        %USERPROFILE%\.roo-state-manager\.env.bak.<ts>   (snapshots rotatifs, N derniers)

    Pourquoi local hors-git et PAS GDrive comme source primaire : le chemin GDrive
    (ROOSYNC_SHARED_PATH) est lui-meme STOCKE dans le .env et differe par machine.
    Si le .env disparait, on ne sait plus ou est GDrive -> impossible de s'auto-reparer
    depuis GDrive (bootstrap). Seul $env:USERPROFILE est toujours defini sans le .env.

    La copie GDrive est faite en best-effort ("juste un backup" offsite) et n'echoue
    jamais le script. Elle n'est PAS octet-pour-octet : le Drive est monte par chaque
    siege, et le mot de passe d'un seul siege (UNIFIED_STORE_PG_URL, role par siege
    depuis #5072 c) y est remplace par un marqueur qui nomme la lane proprietaire
    (myia-ai-01:postgres, #5845). Si une forme de ce mot de passe resiste au masquage, la
    copie partagee n'est pas ecrite et une ligne rouge le dit.

.NOTES
    A executer sur une machine SAINE (dont le .env est valide), manuellement ou en cron.
    Les deux copies LOCALES sont octet-pour-octet (Copy-Item) : les secrets/cles n'y sont
    jamais reserialises. Seule la copie partagee est filtree (voir DESCRIPTION).
#>
[CmdletBinding()]
param(
    # Nombre de snapshots horodates a conserver dans le backup local hors-git.
    [int]$KeepSnapshots = 10,

    # Ne pas tenter la copie offsite GDrive (backup local uniquement).
    [switch]$NoOffsite
)

$ErrorActionPreference = 'Stop'

function Resolve-RepoRoot {
    try {
        $top = (git -C $PSScriptRoot rev-parse --show-toplevel 2>$null | Out-String).Trim()
        if ($top) { return $top }
    } catch {}
    # Fallback : scripts/mcp/ -> deux niveaux au-dessus (Join-Path 2-args pour compat PS 5.1).
    return (Resolve-Path (Join-Path (Join-Path $PSScriptRoot '..') '..')).Path
}

$repoRoot   = Resolve-RepoRoot
$envRelPath = 'mcps/internal/servers/roo-state-manager/.env'
$envPath    = Join-Path $repoRoot $envRelPath

if (-not (Test-Path -LiteralPath $envPath)) {
    Write-Host "[backup-mcp-env] ABORT: source .env introuvable ($envPath). Rien a sauvegarder." -ForegroundColor Yellow
    exit 2
}
# -Force : sans lui, Get-Item REFUSE un .env cache (attribut sur Windows ; nom en point sur
# Linux). Le script tourne sous $ErrorActionPreference = 'Stop' (plus haut) : la lecture
# refusee est une erreur terminante non rattrapee, le script meurt A la lecture, AVANT toute
# branche et AVANT la sauvegarde (rx#5263, meme cause racine que #5254).
if ((Get-Item -LiteralPath $envPath -Force).Length -eq 0) {
    Write-Host "[backup-mcp-env] ABORT: source .env vide ($envPath). Refus de sauvegarder un fichier vide." -ForegroundColor Yellow
    exit 2
}

# --- Backup primaire : local hors-git, chemin machine-independant ---
$backupDir     = Join-Path $env:USERPROFILE '.roo-state-manager'
$primaryBackup = Join-Path $backupDir '.env'
if (-not (Test-Path -LiteralPath $backupDir)) {
    New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
}

Copy-Item -LiteralPath $envPath -Destination $primaryBackup -Force
Write-Host "[backup-mcp-env] OK backup primaire -> $primaryBackup" -ForegroundColor Green

# --- Snapshot rotatif horodate ---
$stamp        = Get-Date -Format 'yyyyMMdd-HHmmss'
$snapshot     = Join-Path $backupDir ".env.bak.$stamp"
Copy-Item -LiteralPath $envPath -Destination $snapshot -Force
Write-Host "[backup-mcp-env] OK snapshot        -> $snapshot" -ForegroundColor Green

# Purge : ne garder que les $KeepSnapshots plus recents.
# -Force : Copy-Item recopie l'attribut Cache, donc sur un siege dont le .env est cache les
# snapshots ecrits deux lignes plus haut sont caches eux aussi -- sans -Force cette
# enumeration ne les voyait pas et la purge ne retirait jamais rien (#5271).
$snaps = Get-ChildItem -LiteralPath $backupDir -Filter '.env.bak.*' -File -Force |
         Sort-Object LastWriteTime -Descending
if ($snaps.Count -gt $KeepSnapshots) {
    $snaps | Select-Object -Skip $KeepSnapshots | ForEach-Object {
        Remove-Item -LiteralPath $_.FullName -Force
        Write-Host "[backup-mcp-env]   purge snapshot -> $($_.Name)" -ForegroundColor DarkGray
    }
}

# --- Copie offsite GDrive : best-effort, "juste un backup", ne fait JAMAIS echouer ---
if (-not $NoOffsite) {
    try {
        # ROOSYNC_SHARED_PATH depuis l'env du process, sinon parse depuis le .env sauvegarde.
        $sharedPath = $env:ROOSYNC_SHARED_PATH
        $machineId  = $env:ROOSYNC_MACHINE_ID
        if (-not $sharedPath -or -not $machineId) {
            foreach ($line in Get-Content -LiteralPath $envPath) {
                if (-not $sharedPath -and $line -match '^\s*ROOSYNC_SHARED_PATH\s*=\s*(.+?)\s*$') { $sharedPath = $Matches[1].Trim('"').Trim("'") }
                if (-not $machineId  -and $line -match '^\s*ROOSYNC_MACHINE_ID\s*=\s*(.+?)\s*$')  { $machineId  = $Matches[1].Trim('"').Trim("'") }
            }
        }
        if (-not $machineId) { $machineId = $env:COMPUTERNAME }

        if ($sharedPath -and (Test-Path -LiteralPath $sharedPath)) {
            $offsiteDir = Join-Path $sharedPath 'mcp-env'
            if (-not (Test-Path -LiteralPath $offsiteDir)) {
                New-Item -ItemType Directory -Path $offsiteDir -Force | Out-Null
            }
            $offsiteBlob = Join-Path $offsiteDir "$machineId.env"
            $offsiteTmp  = Join-Path $offsiteDir "$machineId.env.tmp"

            # The Drive is mounted by every seat. Shared keys may travel this way
            # (security.md); what belongs to one seat may not: the password inside
            # UNIFIED_STORE_PG_URL is the seat role since #5072 (c). The shared copy
            # names the owner lane in its place (#5845); the two local copies above
            # stay byte for byte.
            $sharedMarker = 'REDACTED-ASK-myia-ai-01:postgres'
            # The key's line, active or commented out, value bare or quoted. The password
            # runs to the LAST @ of the authority -- the way a URL parser reads it -- so a
            # password holding a raw @ is swallowed whole, never left in part after it.
            $seatOnlyPattern = '(?m)^(?<k>[ \t]*#?[ \t]*(?:export[ \t]+)?UNIFIED_STORE_PG_URL[ \t]*=[ \t]*["'']?[A-Za-z][A-Za-z0-9+.\-]*://[^:@/\r\n"'']+?:)[^\r\n/?"'']+@'

            # Latin-1 on purpose: one byte per character, both ways -- every line the
            # pattern leaves alone comes out byte for byte, whatever the file's
            # encoding or line endings.
            $latin1     = [System.Text.Encoding]::GetEncoding(28591)
            $sourceText = $latin1.GetString([System.IO.File]::ReadAllBytes($envPath))
            $masked     = [regex]::Matches($sourceText, $seatOnlyPattern).Count
            $sharedText = [regex]::Replace($sourceText, $seatOnlyPattern, '${k}' + $sharedMarker + '@')

            # Fail closed: the pattern knows one form, the file may hold another. A line of
            # the key that still looks like it carries a credential (a raw / or ? in the
            # password, a libpq "password=", another case or prefix), or a masked password
            # still present elsewhere in the file, keeps the WHOLE copy off the Drive.
            # 16 characters: a seat password is far longer, a sample one is not a leak.
            $unmasked = @([regex]::Matches($sharedText, '(?im)^[^\r\n=]*UNIFIED_STORE_PG_URL[^\r\n=]*=[^\r\n]*') |
                Where-Object {
                    $rest = $_.Value.Replace("$sharedMarker@", '')
                    ($rest -match 'password') -or (($rest -split '\?')[0] -match '@')
                }).Count
            foreach ($m in [regex]::Matches($sourceText, $seatOnlyPattern)) {
                $prefixLength = $m.Groups['k'].Length
                $seatPassword = $m.Value.Substring($prefixLength, $m.Value.Length - $prefixLength - 1)
                if ($seatPassword.Length -ge 16 -and $sharedText.Contains($seatPassword)) { $unmasked++ }
            }

            if ($unmasked -gt 0) {
                Write-Host "[backup-mcp-env] REFUS offsite : $unmasked trace(s) d'un mot de passe de siege non masquee(s) (UNIFIED_STORE_PG_URL). Copie partagee NON ecrite, blob existant inchange ; les copies locales sont faites (#5845)." -ForegroundColor Red
            } else {
                # Written beside the blob, then moved over it: never a half-written file
                # under the blob's name, and never the live value there.
                [System.IO.File]::WriteAllText($offsiteTmp, $sharedText, $latin1)
                Move-Item -LiteralPath $offsiteTmp -Destination $offsiteBlob -Force
                Write-Host "[backup-mcp-env] OK offsite GDrive  -> $offsiteBlob (mot de passe de siege masque : $masked ligne(s))" -ForegroundColor Green
            }
        } else {
            Write-Host "[backup-mcp-env] SKIP offsite : ROOSYNC_SHARED_PATH indisponible/inaccessible (backup local suffit)." -ForegroundColor DarkGray
        }
    } catch {
        Write-Host "[backup-mcp-env] WARN offsite GDrive echoue (best-effort, ignore): $($_.Exception.Message)" -ForegroundColor Yellow
    }
}

Write-Host "[backup-mcp-env] DONE." -ForegroundColor Cyan
exit 0
