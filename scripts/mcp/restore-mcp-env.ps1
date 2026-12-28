<#
.SYNOPSIS
    Restaure le .env du MCP roo-state-manager depuis le backup LOCAL hors-git
    (bootstrap-safe, ZERO dependance GDrive).

.DESCRIPTION
    Remediation #2772 (incident web1 : .env supprime -> MCP DOWN 28h sans alarme).

    Ordre de restauration (aucune ne depend d'un .env present, donc bootstrap-safe) :
      1. %USERPROFILE%\.roo-state-manager\.env            (backup primaire)
      2. %USERPROFILE%\.roo-state-manager\.env.bak.<ts>   (snapshot le plus recent)
      3. ECHEC BRUYANT (exit 1) : aucun backup local -> vraie catastrophe (cas web1).
         GDrive n'est PAS tente ici : son chemin (ROOSYNC_SHARED_PATH) vit dans le
         .env manquant et differe par machine -> inutilisable en bootstrap.
         Action requise : re-propagation manuelle (message autodestructeur + PJ) ou
         copie manuelle depuis le blob GDrive offsite si le chemin est connu.
         Dans ce blob, le mot de passe de UNIFIED_STORE_PG_URL est masque : valeur a demander a la lane myia-ai-01:postgres (#5845).

    Copie octet-pour-octet (Copy-Item) : secrets/cles jamais reserialises.
    Idempotent : si le .env cible existe deja et est non-vide, no-op sauf -Force.

.NOTES
    Appele par la garde pre-flight des spawn scripts quand le .env manque, ou
    manuellement. Retourne 0 si le .env est present (restaure ou deja la), 1 sinon.
#>
[CmdletBinding()]
param(
    # Ecraser le .env cible meme s'il est deja present et non-vide.
    [switch]$Force,

    # Verifier apres restauration que les vars dures requises sont presentes
    # (noms uniquement, jamais les valeurs).
    [switch]$VerifyVars
)

$ErrorActionPreference = 'Stop'

function Resolve-RepoRoot {
    try {
        $top = (git -C $PSScriptRoot rev-parse --show-toplevel 2>$null | Out-String).Trim()
        if ($top) { return $top }
    } catch {}
    return (Resolve-Path (Join-Path (Join-Path $PSScriptRoot '..') '..')).Path
}

$repoRoot   = Resolve-RepoRoot
$envRelPath = 'mcps/internal/servers/roo-state-manager/.env'
$envPath    = Join-Path $repoRoot $envRelPath

# --- No-op si deja present et non-vide (sauf -Force) ---
# -Force : sans lui, Get-Item REFUSE un .env cache (attribut sur Windows ; nom en point sur
# Linux, donc tout hote non-Windows) alors que Test-Path le voit -- meme cause que #5250,
# mesuree le 09/12 sous #5254. Sous $ErrorActionPreference = 'Stop', la ligne 50 mourait donc
# avant toute ecriture, pour un .env cache vide ou non : le remede nomme par [ENV-MISSING] (#5218).
if ((Test-Path -LiteralPath $envPath) -and ((Get-Item -LiteralPath $envPath -Force).Length -gt 0) -and (-not $Force)) {
    Write-Host "[restore-mcp-env] .env deja present et non-vide -> no-op ($envPath)." -ForegroundColor DarkGray
    exit 0
}

$backupDir     = Join-Path $env:USERPROFILE '.roo-state-manager'
$primaryBackup = Join-Path $backupDir '.env'
$source        = $null

# 1. Backup primaire local hors-git.
if ((Test-Path -LiteralPath $primaryBackup) -and ((Get-Item -LiteralPath $primaryBackup -Force).Length -gt 0)) {
    $source = $primaryBackup
} else {
    # 2. Snapshot rotatif le plus recent.
    # -Force : the snapshots inherit the Hidden attribute of the .env they copy (#5271), so
    # without it this fallback found none on a seat whose .env is hidden -- exactly where
    # the local remedy is needed (the [ENV-MISSING] path of #5218).
    if (Test-Path -LiteralPath $backupDir) {
        $snap = Get-ChildItem -LiteralPath $backupDir -Filter '.env.bak.*' -File -Force -ErrorAction SilentlyContinue |
                Where-Object { $_.Length -gt 0 } |
                Sort-Object LastWriteTime -Descending |
                Select-Object -First 1
        if ($snap) { $source = $snap.FullName }
    }
}

# 3. Echec bruyant : aucun backup local.
if (-not $source) {
    Write-Host "[restore-mcp-env] CRITICAL: aucun backup local hors-git trouve dans $backupDir." -ForegroundColor Red
    Write-Host "[restore-mcp-env] Le .env ne peut PAS etre restaure automatiquement (bootstrap impossible)." -ForegroundColor Red
    Write-Host "[restore-mcp-env] Action requise: re-propagation manuelle des secrets (message autodestructeur + PJ)" -ForegroundColor Red
    Write-Host "[restore-mcp-env]   ou copie manuelle depuis le blob GDrive offsite (chemin ROOSYNC_SHARED_PATH connu)." -ForegroundColor Red
    Write-Host "[restore-mcp-env]   Dans ce blob, le mot de passe de UNIFIED_STORE_PG_URL est masque : demander la valeur a myia-ai-01:postgres (#5845)." -ForegroundColor Red
    exit 1
}

# S'assurer que le repertoire cible existe (le submodule peut avoir ete partiellement nuke).
$envDir = Split-Path -Parent $envPath
if (-not (Test-Path -LiteralPath $envDir)) {
    New-Item -ItemType Directory -Path $envDir -Force | Out-Null
}

# A hidden source makes the restored .env hidden, whether the live name is new or an already
# existing empty file (Copy-Item carries the attribute; measured on Windows under PS 5.1 and
# pwsh 7, #5271). Kept on purpose and written down here: hidden is the state the founding seat
# measures, and the size readers carry -Force since rx#5260, so a hidden live .env is worked
# with, not against. Lifting the attribute would change a seat state -- a separate decision,
# not this remedy's.
Copy-Item -LiteralPath $source -Destination $envPath -Force
Write-Host "[restore-mcp-env] OK .env restaure depuis $source" -ForegroundColor Green

# --- Verification optionnelle des vars dures (noms seulement) ---
if ($VerifyVars) {
    $required = @('ROOSYNC_SHARED_PATH', 'ROOSYNC_MACHINE_ID')
    $content  = Get-Content -LiteralPath $envPath
    $missing  = @()
    foreach ($var in $required) {
        if (-not ($content | Where-Object { $_ -match "^\s*$([regex]::Escape($var))\s*=\s*\S" })) {
            $missing += $var
        }
    }
    # Au moins une cle d'embeddings requise (EMBEDDING_API_KEY prefere, sinon OPENAI_API_KEY).
    $hasEmbKey = $content | Where-Object { $_ -match '^\s*(EMBEDDING_API_KEY|OPENAI_API_KEY)\s*=\s*\S' }
    if (-not $hasEmbKey) { $missing += 'EMBEDDING_API_KEY|OPENAI_API_KEY' }

    if ($missing.Count -gt 0) {
        Write-Host "[restore-mcp-env] WARN: .env restaure mais vars dures manquantes: $($missing -join ', ')" -ForegroundColor Yellow
        Write-Host "[restore-mcp-env] Le backup local est peut-etre incomplet/perime." -ForegroundColor Yellow
        exit 1
    }
    Write-Host "[restore-mcp-env] OK vars dures presentes." -ForegroundColor Green
}

Write-Host "[restore-mcp-env] DONE." -ForegroundColor Cyan
exit 0
