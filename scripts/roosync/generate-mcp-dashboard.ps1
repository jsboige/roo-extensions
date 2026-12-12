# generate-mcp-dashboard.ps1
# Compare les MCPs entre les 5 machines et génère un dashboard
# Issue #345 - Dashboard diffs MCP 5 machines

param(
    [string]$Baseline = "myia-ai-01",
    [string]$OutputDir = $null  # Défaut : <dépôt>/outputs (local, gitignoré) — #5257
)

# #5257 : le rapport MCP est un artefact DÉRIVÉ, local. Son défaut ne tombe plus
# dans $env:ROOSYNC_SHARED_PATH/dashboards : cet écrivain réécrivait un fichier
# GDrive hors PG et hors miroir d'export, ce qui invalidait durablement le
# critère de gel de la famille `dashboards` (#4131). ROOSYNC_SHARED_PATH reste
# requis, mais comme ENTRÉE seule (les inventaires comparés) — Bug #368 vaut
# toujours en lecture.
if (-not $OutputDir) {
    if (-not $env:ROOSYNC_SHARED_PATH) {
        Write-Error "ROOSYNC_SHARED_PATH non configuré - impossible de lire les inventaires"
        exit 1
    }
    $repoRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
    $OutputDir = Join-Path $repoRoot "outputs"
}

# Fix #413 : ROOSYNC_SHARED_PATH absent mais -OutputDir fourni — le chemin partagé se
# déduit du parent de la sortie, à UNE condition : que ce parent porte le dossier
# `inventories` lu plus bas (Bug #368). Avant #5257 la sortie finissait par /dashboards
# et la déduction était juste par construction ; avec le défaut <dépôt>/outputs, le
# parent est la racine du dépôt — déduire sans contrôle y cherchait des inventaires
# absents et rendait un dashboard VIDE, exit 0 (revue de rx#5284, R2). Sans inventaire
# sous le parent : même refus explicite que la garde ci-dessus.
if (-not $env:ROOSYNC_SHARED_PATH -and $OutputDir) {
    $parentDir = Split-Path $OutputDir -Parent
    if ($parentDir -and (Test-Path -LiteralPath (Join-Path $parentDir "inventories") -PathType Container)) {
        $env:ROOSYNC_SHARED_PATH = $parentDir
        Write-Host "ROOSYNC_SHARED_PATH dérivé de OutputDir: $parentDir" -ForegroundColor DarkYellow
    }
    else {
        Write-Error "ROOSYNC_SHARED_PATH non configuré et aucun dossier 'inventories' sous '$parentDir' - impossible de lire les inventaires"
        exit 1
    }
}

# Configuration
$Machines = @("myia-ai-01", "myia-po-2023", "myia-po-2024", "myia-po-2025", "myia-po-2026", "myia-web1")
# Fichier fixe (plus de timestamp) - Issue #799 fix: renommé pour ne pas écraser le global dashboard
$OutputFile = Join-Path $OutputDir "mcp-dashboard.md"

# Créer le répertoire de sortie si nécessaire
if (-not (Test-Path $OutputDir)) {
    New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null
}

Write-Host "=== Génération du Dashboard MCP ===" -ForegroundColor Cyan
Write-Host "Baseline: $Baseline" -ForegroundColor Yellow
Write-Host "Machines: $($Machines -join ', ')" -ForegroundColor Yellow
Write-Host "Output: $OutputFile" -ForegroundColor Yellow
Write-Host ""

# Initialiser le contenu du dashboard
$Dashboard = @"
# Dashboard MCP - Comparaison des Configurations

**Généré:** $(Get-Date -Format "yyyy-MM-dd HH:mm:ss")
**Baseline:** $Baseline
**Granularité:** MCP uniquement

---

## Résumé

| Machine | Status Inventaire | Diffs MCP vs Baseline |
|---------|-------------------|----------------------|
"@

# Fonction pour vérifier si un inventaire existe
function Test-InventoryExists {
    param([string]$MachineId)

    # CORRECTION Bug #368: Utiliser ROOSYNC_SHARED_PATH, pas de chemin local
    $InventoriesDir = Join-Path $env:ROOSYNC_SHARED_PATH "inventories"

    # Essayer les trois formats de nom possibles
    $InventoryPath1 = Join-Path $InventoriesDir "$MachineId-inventory.json"
    $InventoryPath2 = Join-Path $InventoriesDir "machine-inventory-$MachineId.json"
    $InventoryPath3 = Join-Path $InventoriesDir "$MachineId.json"

    return (Test-Path $InventoryPath1) -or (Test-Path $InventoryPath2) -or (Test-Path $InventoryPath3)
}

# Fonction pour lire un inventaire de machine
function Get-MachineInventory {
    param([string]$MachineId)

    $InventoriesDir = Join-Path $env:ROOSYNC_SHARED_PATH "inventories"

    # Essayer les trois formats de nom possibles
    $InventoryPath1 = Join-Path $InventoriesDir "$MachineId-inventory.json"
    $InventoryPath2 = Join-Path $InventoriesDir "machine-inventory-$MachineId.json"
    $InventoryPath3 = Join-Path $InventoriesDir "$MachineId.json"

    $inventoryPath = $null
    if (Test-Path $InventoryPath1) { $inventoryPath = $InventoryPath1 }
    elseif (Test-Path $InventoryPath2) { $inventoryPath = $InventoryPath2 }
    elseif (Test-Path $InventoryPath3) { $inventoryPath = $InventoryPath3 }

    if ($inventoryPath) {
        try {
            $content = Get-Content $inventoryPath -Raw | ConvertFrom-Json
            return $content
        } catch {
            Write-Host "Erreur lors de la lecture de l'inventaire ${MachineId}: $($_)" -ForegroundColor Red
            return $null
        }
    }
    return $null
}

# Fonction pour comparer les configurations MCP entre deux machines
function Get-McpDiffs {
    param(
        [string]$Source,
        [string]$Target
    )

    try {
        # Lire les inventaires
        $sourceInventory = Get-MachineInventory -MachineId $Source
        $targetInventory = Get-MachineInventory -MachineId $Target

        if (-not $sourceInventory) {
            return @{
                Success = $false
                Error = "Inventaire source introuvable: $Source"
            }
        }

        if (-not $targetInventory) {
            return @{
                Success = $false
                Error = "Inventaire cible introuvable: $Target"
            }
        }

        # Extraire les configurations MCP (tableau d'objets)
        $sourceMcps = $sourceInventory.inventory.mcpServers
        $targetMcps = $targetInventory.inventory.mcpServers

        $diffs = @()

        # Créer des dictionnaires par nom de MCP
        $sourceMcpDict = @{}
        foreach ($mcp in $sourceMcps) {
            $sourceMcpDict[$mcp.name] = $mcp
        }

        $targetMcpDict = @{}
        foreach ($mcp in $targetMcps) {
            $targetMcpDict[$mcp.name] = $mcp
        }

        # Comparer les serveurs MCP
        $allMcpNames = @($sourceMcpDict.Keys) + @($targetMcpDict.Keys) | Sort-Object -Unique

        foreach ($mcpName in $allMcpNames) {
            $sourceMcp = $sourceMcpDict[$mcpName]
            $targetMcp = $targetMcpDict[$mcpName]

            if (-not $sourceMcp) {
                # MCP présent uniquement dans la cible
                $diffs += @{
                    path = "inventory.mcpServers.$mcpName"
                    type = "added"
                    severity = "INFO"
                    description = "MCP '$mcpName' présent uniquement sur $Target"
                }
            } elseif (-not $targetMcp) {
                # MCP présent uniquement dans la source
                $diffs += @{
                    path = "inventory.mcpServers.$mcpName"
                    type = "removed"
                    severity = "WARNING"
                    description = "MCP '$mcpName' présent uniquement sur $Source"
                }
            } else {
                # Comparer les propriétés du MCP
                $sourceValue = $sourceMcp | ConvertTo-Json -Compress
                $targetValue = $targetMcp | ConvertTo-Json -Compress

                if ($sourceValue -ne $targetValue) {
                    $diffs += @{
                        path = "inventory.mcpServers.$mcpName"
                        type = "modified"
                        severity = "INFO"
                        description = "MCP '$mcpName' diffère entre $Source et $Target"
                    }
                }
            }
        }

        return @{
            Success = $true
            TotalDiffs = $diffs.Count
            McpDiffs = $diffs.Count
            Details = $diffs
            SourceMcpDict = $sourceMcpDict
            TargetMcpDict = $targetMcpDict
        }
    } catch {
        Write-Host "Erreur lors de la comparaison ${Source} vs ${Target}: $_" -ForegroundColor Red
        return @{
            Success = $false
            Error = $_.Exception.Message
        }
    }
}

# Pass 1: Collect results and build summary table
$MachineResults = @{}
foreach ($Machine in $Machines) {
    Write-Host "Traitement de $Machine..." -ForegroundColor Cyan

    if ($Machine -eq $Baseline) {
        $Dashboard += "`n| $Machine | ✅ Baseline | - |"
        $MachineResults[$Machine] = @{ Type = "baseline" }
        Write-Host "  → Baseline (pas de comparaison)" -ForegroundColor Green
    } else {
        $hasInventory = Test-InventoryExists -MachineId $Machine

        if (-not $hasInventory) {
            $Dashboard += "`n| $Machine | ❌ Inventaire manquant | Bootstrap requis |"
            $MachineResults[$Machine] = @{ Type = "missing" }
            Write-Host "  → Inventaire manquant" -ForegroundColor Yellow
        } else {
            Write-Host "  → Comparaison avec $Baseline..." -ForegroundColor Yellow
            $diffResult = Get-McpDiffs -Source $Baseline -Target $Machine

            if ($diffResult.Success) {
                $diffCount = $diffResult.McpDiffs
                $Dashboard += "`n| $Machine | ✅ Disponible | $diffCount diffs |"
                $MachineResults[$Machine] = @{ Type = "ok"; DiffResult = $diffResult; DiffCount = $diffCount }
                Write-Host "  → $diffCount diffs MCP détectés" -ForegroundColor Green
            } else {
                $Dashboard += "`n| $Machine | ⚠️ Erreur comparaison | $($diffResult.Error) |"
                $MachineResults[$Machine] = @{ Type = "error" }
                Write-Host "  → Erreur: $($diffResult.Error)" -ForegroundColor Red
            }
        }
    }
}

# Pass 2: Add detail sections for machines with diffs
foreach ($Machine in $Machines) {
    $result = $MachineResults[$Machine]
    if ($result.Type -ne "ok" -or $result.DiffCount -eq 0) { continue }

    $diffResult = $result.DiffResult
    $diffCount = $result.DiffCount

    $Dashboard += "`n`n### $Machine - $diffCount diffs vs $Baseline`n`n"
    $Dashboard += "| Élément | Type | Recommandation | Avant | Après |`n"
    $Dashboard += "|---------|------|----------------|-------|-------|`n"

    $mcpNames = @()
    foreach ($diff in $diffResult.Details) {
        $mcpName = if ($diff.path -match 'mcpServers\.(.+)$') { $matches[1] } else { "unknown" }
        $diffType = if ($diff.type) { $diff.type } else { "unknown" }

        $action = switch ($diffType) {
            "removed" { "Installer depuis baseline" }
            "added" { "À évaluer (absent baseline)" }
            "modified" { "Aligner sur baseline" }
            default { "À vérifier" }
        }

        $beforeValue = ""
        $afterValue = ""
        if ($diffType -eq "modified") {
            $sourceMcp = $diffResult.SourceMcpDict[$mcpName]
            $targetMcp = $diffResult.TargetMcpDict[$mcpName]
            if ($sourceMcp -and $targetMcp) {
                $beforeValue = ($sourceMcp | ConvertTo-Json -Compress -Depth 3)
                $afterValue = ($targetMcp | ConvertTo-Json -Compress -Depth 3)
                if ($beforeValue.Length -gt 100) { $beforeValue = $beforeValue.Substring(0, 100) + "..." }
                if ($afterValue.Length -gt 100) { $afterValue = $afterValue.Substring(0, 100) + "..." }
            }
        }

        $Dashboard += "| ``$mcpName`` | $diffType | $action | ``$beforeValue`` | ``$afterValue`` |`n"
        if ($diffType -in @("removed", "modified")) {
            $mcpNames += "mcp:$mcpName"
        }
    }

    if ($mcpNames.Count -gt 0) {
        $targets = $mcpNames -join '", "'
        $Dashboard += "`n**Commande pour aligner sur baseline:**`n"
        $Dashboard += "``````powershell`n"
        $Dashboard += "roosync_apply_config({ targets: [""$targets""], machineId: ""$Baseline"" })`n"
        $Dashboard += "```````n"
    }
}

# Ajouter les métadonnées
$Dashboard += @"

---

## Métriques

| Métrique | Valeur |
|----------|--------|
| **Machines analysées** | $($Machines.Count) |
| **Machines avec inventaire** | $(($Machines | Where-Object { Test-InventoryExists -MachineId $_ }).Count) |
| **Machines sans inventaire** | $(($Machines | Where-Object { -not (Test-InventoryExists -MachineId $_) }).Count) |
| **Baseline** | $Baseline |

---

## Notes

- Les machines sans inventaire nécessitent un bootstrap via `roosync_get_machine_inventory`
- Les diffs MCP uniquement sont affichés (granularité `mcp`)
- Pour voir tous les diffs, utiliser `compare_config` avec granularité `full`

---

**Script:** `scripts/roosync/generate-mcp-dashboard.ps1`
**Issue:** #345
"@

# Écrire le fichier
$Dashboard | Out-File -FilePath $OutputFile -Encoding UTF8

Write-Host ""
Write-Host "=== Dashboard généré avec succès ===" -ForegroundColor Green
Write-Host "Fichier: $OutputFile" -ForegroundColor Yellow
Write-Host ""
