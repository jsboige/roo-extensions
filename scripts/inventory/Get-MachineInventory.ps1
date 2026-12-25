<#
.SYNOPSIS
    Collecte l'inventaire complet de configuration d'une machine Roo
.DESCRIPTION
    Script reutilisable pour collecter toutes les informations de configuration
.PARAMETER MachineId
    L'identifiant de la machine (par defaut: hostname)
.PARAMETER OutputPath
    Le chemin de sortie pour le fichier JSON d'inventaire
.EXAMPLE
    .\Get-MachineInventory.ps1 -MachineId "myia-po-2024"
#>
# Recommandations PowerShell (Tâche 2.24):
# - Set-StrictMode pour détecter les erreurs de typage
# - Utilisation de [hashtable] explicite au lieu de PSObject
# - Ajout de timeouts pour éviter les blocages
# CORRECTION: Désactiver Set-StrictMode car il empêche l'utilisation de variables $null
# Set-StrictMode -Version Latest

param(
    [Parameter(Mandatory=$false)]
    [string]$MachineId = $env:COMPUTERNAME.ToLower(),

    [Parameter(Mandatory=$false)]
    [string]$OutputPath,

    [Parameter(Mandatory=$false)]
    [string]$SharedStatePath
)

$ErrorActionPreference = 'Stop'
# Définir OutputPath avec chemin absolu basé sur SharedStatePath si non fourni
# CORRECTION SDDD : Utiliser SharedStatePath passé en paramètre pour RooSync
# #4131 G-INV : la ligne `$OutputPath = $null` qui vivait ici écrasait
# inconditionnellement le paramètre -OutputPath (un paramètre déclaré est déjà
# initialisé : la ligne ne protégeait de rien, StrictMode étant par ailleurs
# désactivé). Conséquence mesurée : la sortie partait TOUJOURS vers
# $SharedStatePath\inventories, donc sur G: — c'est ce qui empêchait de
# produire l'inventaire localement avant de le publier PG-first.

if (-not $OutputPath) {
    if (-not $SharedStatePath) {
        Write-Error "ERREUR CRITIQUE: SharedStatePath n'est pas fourni. Veuillez passer le paramètre -SharedStatePath."
        exit 1
    }
    $inventoriesDir = Join-Path $SharedStatePath "inventories"
    if (-not (Test-Path $inventoriesDir)) {
        New-Item -ItemType Directory -Path $inventoriesDir -Force | Out-Null
    }
    # CORRECTION : Le nom du fichier doit commencer par le machineId pour que le wrapper TypeScript le trouve
    # Format attendu par InventoryCollectorWrapper : {machineId}*.json (ex: myia-po-2026.json)
    $OutputPath = Join-Path $inventoriesDir "$($MachineId.ToLower()).json"
}

# Configuration des chemins
# CORRECTION: Trouver la racine roo-extensions de manière fiable
# 1. Utiliser ROOSYNC_ROOT si défini (priorité)
# 2. Sinon, remonter depuis $PSScriptRoot jusqu'à trouver .git ou CLAUDE.md
function Find-RooExtensionsRoot {
    param([string]$StartPath)

    $currentPath = $StartPath
    $maxDepth = 10  # Limite pour éviter boucle infinie
    $depth = 0

    while ($depth -lt $maxDepth) {
        # Vérifier si c'est la racine roo-extensions (présence de CLAUDE.md et .git)
        $claudeMd = Join-Path $currentPath "CLAUDE.md"
        $gitDir = Join-Path $currentPath ".git"

        if ((Test-Path $claudeMd) -and (Test-Path $gitDir)) {
            return $currentPath
        }

        # Remonter d'un niveau
        $parentPath = Split-Path -Parent $currentPath
        if (-not $parentPath -or $parentPath -eq $currentPath) {
            break  # Atteint la racine du système de fichiers
        }
        $currentPath = $parentPath
        $depth++
    }

    return $null
}

# Priorité 1: Variable d'environnement explicite
if ($env:ROOSYNC_ROOT -and (Test-Path $env:ROOSYNC_ROOT)) {
    $RooExtensionsPath = $env:ROOSYNC_ROOT
    Write-Host "  RooExtensionsPath depuis ROOSYNC_ROOT: $RooExtensionsPath" -ForegroundColor Gray
}
# Priorité 2: Chercher depuis $PSScriptRoot (scripts/inventory/)
elseif ($PSScriptRoot) {
    $foundRoot = Find-RooExtensionsRoot -StartPath $PSScriptRoot
    if ($foundRoot) {
        $RooExtensionsPath = $foundRoot
        Write-Host "  RooExtensionsPath trouve depuis PSScriptRoot: $RooExtensionsPath" -ForegroundColor Gray
    }
}

# Priorité 3: Fallback sur le chemin relatif original
if (-not $RooExtensionsPath) {
    $RooExtensionsPath = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
    Write-Host "  RooExtensionsPath fallback relatif: $RooExtensionsPath" -ForegroundColor Yellow
}
. "$PSScriptRoot\..\common\extension-paths.ps1"
# #3135 — Zoo-only hosts: probe the installed extension instead of hardcoding
# RooCode, so the published inventory carries the real mcpServers (Zoo here)
# instead of a degraded "absent" entry that makes compare_config refuse to diff.
$ActiveExtension = Get-ActiveExtension
$McpSettingsPath = Get-McpSettingsPath -Extension $ActiveExtension
$RooConfigPath = "$RooExtensionsPath\roo-config"
$ScriptsPath = "$RooExtensionsPath\scripts"

Write-Host "Collecte de l'inventaire pour la machine: $MachineId" -ForegroundColor Cyan

# Initialiser l'inventaire
$inventory = @{
    machineId = $MachineId
    timestamp = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ss.fffZ")
    inventory = @{
        mcpServers = @()
        slashCommands = @()
        terminalCommands = @{
            allowed = @()
            restricted = @()
        }
        rooModes = @()
        sdddSpecs = @()
        scripts = @{
            categories = @{}
            all = @()
        }
        tools = @{}
        systemInfo = @{
            os = [System.Environment]::OSVersion.VersionString
            hostname = $env:COMPUTERNAME
            username = $env:USERNAME
            powershellVersion = $PSVersionTable.PSVersion.ToString()
        }
    }
    paths = @{
        rooExtensions = $RooExtensionsPath
        mcpSettings = $McpSettingsPath
        mcpSettingsSource = $ActiveExtension
        rooConfig = $RooConfigPath
        scripts = $ScriptsPath
    }
}

# ===============================
# 1. Configuration MCP
# ===============================
Write-Host "`nCollecte des serveurs MCP..." -ForegroundColor Yellow
try {
    if (Test-Path $McpSettingsPath) {
        $mcpSettings = Get-Content $McpSettingsPath -Raw | ConvertFrom-Json
        foreach ($server in $mcpSettings.mcpServers.PSObject.Properties) {
            $serverInfo = @{
                name = $server.Name
                enabled = -not $server.Value.disabled
                autoStart = $server.Value.autoStart
                description = $server.Value.description
                command = $server.Value.command
                transportType = $server.Value.transportType
                alwaysAllow = $server.Value.alwaysAllow
            }
            $inventory.inventory.mcpServers += $serverInfo

            # FIX LIGNE 82: Remplacement expression inline par structure if/else standard
            if ($serverInfo.enabled) {
                Write-Host "  OK $($server.Name) [ACTIF]" -ForegroundColor Green
            } else {
                Write-Host "  OK $($server.Name) [DESACTIVE]" -ForegroundColor Green
            }
        }
    } else {
        Write-Host "  Fichier mcp_settings.json non trouve" -ForegroundColor Yellow
        $inventory.inventory.mcpServers += @{
            status = "absent"
            path = $McpSettingsPath
        }
    }
} catch {
    Write-Host "  Erreur lors de la lecture MCP: $_" -ForegroundColor Red
    $inventory.inventory.mcpServers += @{ status = "error"; error = $_.Exception.Message }
}

# ===============================
# 2. Modes Roo
# ===============================
Write-Host "`nCollecte des modes Roo..." -ForegroundColor Yellow
try {
    $modesPath = "$RooConfigPath\settings\modes.json"
    if (Test-Path $modesPath) {
        $modesConfig = Get-Content $modesPath -Raw | ConvertFrom-Json
        foreach ($mode in $modesConfig.modes) {
            $modeInfo = @{
                slug = $mode.slug
                name = $mode.name
                description = $mode.description
                defaultModel = $mode.defaultModel
                tools = $mode.tools
                allowedFilePatterns = $mode.allowedFilePatterns
            }
            $inventory.inventory.rooModes += $modeInfo
            Write-Host "  OK $($mode.name) ($($mode.slug))" -ForegroundColor Green
        }
    } else {
        Write-Host "  Fichier modes.json non trouve" -ForegroundColor Yellow
        $inventory.inventory.rooModes += @{ status = "absent" }
    }
} catch {
    Write-Host "  Erreur lors de la lecture des modes: $_" -ForegroundColor Red
    $inventory.inventory.rooModes += @{ status = "error"; error = $_.Exception.Message }
}

# ===============================
# 3. Specifications SDDD - SIMPLIFICATION "Écuries d'Augias"
# ===============================
Write-Host "`nSpecs SDDD: SKIP (simplifie)" -ForegroundColor Gray
# Les specs ne sont pas utiles pour la comparaison des configurations
$inventory.inventory.sdddSpecs = @()

# ===============================
# 4. Scripts disponibles - SIMPLIFICATION "Écuries d'Augias"
# ===============================
Write-Host "`nScripts: SKIP (simplifie - gain ~70KB)" -ForegroundColor Gray
# Les scripts ne sont pas utiles pour la comparaison des configurations
# et gonflent l'inventaire de 70+ KB
$inventory.inventory.scripts = @{
    categories = @{}
    all = @()
}

# ===============================
# 5. Outils installes (CORRECTION SDDD v1.2: Collecte sécurisée)
# ===============================
Write-Host "`nVerification des outils..." -ForegroundColor Yellow
try {
    # PowerShell version (déjà disponible dans systemInfo)
    $inventory.inventory.tools.powershell = @{
        version = $PSVersionTable.PSVersion.ToString()
    }
    Write-Host "  OK PowerShell $($PSVersionTable.PSVersion)" -ForegroundColor Green

    # Node version (vérification rapide avec timeout)
    try {
        $job = Start-Job -ScriptBlock { node --version 2>$null }
        $job | Wait-Job -Timeout 5 | Out-Null
        if ($job.State -eq 'Completed') {
            $nodeVersion = Receive-Job -Job $job
            if ($nodeVersion) {
                $inventory.inventory.tools.node = @{
                    version = $nodeVersion.Trim()
                }
                Write-Host "  OK Node $nodeVersion" -ForegroundColor Green
            } else {
                Write-Host "  Node non trouvé" -ForegroundColor Yellow
            }
        } else {
            Write-Host "  Node: timeout (5s)" -ForegroundColor Yellow
        }
        Remove-Job -Job $job -Force -ErrorAction SilentlyContinue
    } catch {
        Write-Host "  Node non disponible" -ForegroundColor Yellow
    }

    # Python version (vérification rapide avec timeout)
    try {
        $job = Start-Job -ScriptBlock { python --version 2>&1 }
        $job | Wait-Job -Timeout 5 | Out-Null
        if ($job.State -eq 'Completed') {
            $pythonVersion = Receive-Job -Job $job
            if ($pythonVersion) {
                $inventory.inventory.tools.python = @{
                    version = $pythonVersion.Trim()
                }
                Write-Host "  OK Python $pythonVersion" -ForegroundColor Green
            } else {
                Write-Host "  Python non trouvé" -ForegroundColor Yellow
            }
        } else {
            Write-Host "  Python: timeout (5s)" -ForegroundColor Yellow
        }
        Remove-Job -Job $job -Force -ErrorAction SilentlyContinue
    } catch {
        Write-Host "  Python non disponible" -ForegroundColor Yellow
    }
} catch {
    Write-Host "  Erreur lors de la vérification des outils: $_" -ForegroundColor Red
}

# ===============================
# 6. Système et Hardware (CORRECTION SDDD v1.2: Collecte sécurisée)
# ===============================
Write-Host "`nCollecte des informations système et matérielles..." -ForegroundColor Yellow
try {
    # Architecture (sans blocage)
    $inventory.inventory.systemInfo.architecture = [System.Environment]::GetEnvironmentVariable("PROCESSOR_ARCHITECTURE")
    Write-Host "  OK Architecture: $($inventory.inventory.systemInfo.architecture)" -ForegroundColor Green

    # Uptime (sans blocage)
    $uptime = [System.Environment]::TickCount64 / 1000
    $inventory.inventory.systemInfo.uptime = $uptime
    Write-Host "  OK Uptime: $uptime secondes" -ForegroundColor Green

    # CPU (sans blocage)
    $inventory.inventory.systemInfo.processor = [System.Environment]::GetEnvironmentVariable("PROCESSOR_IDENTIFIER")
    $inventory.inventory.systemInfo.cpuCores = [System.Environment]::ProcessorCount
    $inventory.inventory.systemInfo.cpuThreads = [System.Environment]::ProcessorCount
    Write-Host "  OK CPU: $($inventory.inventory.systemInfo.cpuCores) cœurs" -ForegroundColor Green

    # Git Configuration (NOUVEAU #391)
    Write-Host "  Git Configuration..." -ForegroundColor Cyan
    try {
        $gitVersion = git --version 2>$null
        if ($gitVersion) {
            $inventory.inventory.systemInfo.git = @{
                version = ($gitVersion -split " ")[0..1] -join " "
                userName = git config --get user.name 2>$null
                autoCRLF = git config --get core.autocrlf 2>$null
            }
            Write-Host "  OK Git $($inventory.inventory.systemInfo.git.version)" -ForegroundColor Green
        }
    } catch {
        Write-Host "  Git non disponible" -ForegroundColor Yellow
    }

    # CLI Versions (NOUVEAU #391)
    Write-Host "  CLI Versions..." -ForegroundColor Cyan
    # GitHub CLI
    try {
        $ghVersion = gh --version 2>$null
        if ($LASTEXITCODE -eq 0) {
            $inventory.inventory.tools.gh = ($ghVersion -split " ")[0..1] -join " "
            Write-Host "  OK gh $ghVersion" -ForegroundColor Green
        }
    } catch {
        Write-Host "  gh non disponible" -ForegroundColor Yellow
    }
    # npm
    try {
        $npmVersion = npm --version 2>$null
        if ($npmVersion) {
            $inventory.inventory.tools.npm = $npmVersion
            Write-Host "  OK npm $npmVersion" -ForegroundColor Green
        }
    } catch {
        Write-Host "  npm non disponible" -ForegroundColor Yellow
    }
    # Docker
    try {
        $dockerVersion = docker --version 2>$null
        if ($dockerVersion) {
            $inventory.inventory.tools.docker = $dockerVersion
            Write-Host "  OK docker $dockerVersion" -ForegroundColor Green
        }
    } catch {
        Write-Host "  docker non disponible" -ForegroundColor Yellow
    }
    # TypeScript (via npx)
    try {
        $tscVersion = npx tsc --version 2>$null
        if ($tscVersion) {
            $inventory.inventory.tools.tsc = $tscVersion
            Write-Host "  OK tsc $tscVersion" -ForegroundColor Green
        }
    } catch {
        Write-Host "  tsc non disponible" -ForegroundColor Yellow
    }

    # PowerShell Profile (NOUVEAU #391)
    Write-Host "  PowerShell Profile..." -ForegroundColor Cyan
    $psProfilePath = $PROFILE
    $psProfileHash = if (Test-Path $PROFILE) { (Get-FileHash -Path $PROFILE -Algorithm SHA256).Hash.Substring(0, 16) } else { "No profile" }
    $inventory.inventory.systemInfo.psProfile = @{
        path = $psProfilePath
        hash = $psProfileHash
    }
    Write-Host "  OK Profile: $psProfilePath" -ForegroundColor Green

    # Mémoire (via CIM, fiable et non-bloquant)
    try {
        $cs = Get-CimInstance -ClassName Win32_ComputerSystem -ErrorAction SilentlyContinue
        $os = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction SilentlyContinue
        $totalMemory = if ($cs) { $cs.TotalPhysicalMemory } else { 0 }
        $availableMemory = if ($os) { $os.FreePhysicalMemory * 1024 } else { 0 }
    } catch {
        $totalMemory = 0
        $availableMemory = 0
        Write-Host "  Avertissement mémoire: $_" -ForegroundColor Yellow
    }
    $inventory.inventory.systemInfo.totalMemory = $totalMemory
    $inventory.inventory.systemInfo.availableMemory = $availableMemory
    Write-Host "  OK Mémoire: $([math]::Round($totalMemory/1GB, 2)) GB total, $([math]::Round($availableMemory/1GB, 2)) GB libre" -ForegroundColor Green

    # Disques (collecte limitée sans blocage)
    try {
        $disks = Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Used -gt 0 } | Select-Object -First 5
        $inventory.inventory.systemInfo.disks = @()
        foreach ($disk in $disks) {
            $diskInfo = @{
                drive = $disk.Name
                size = $disk.Used + $disk.Free
                free = $disk.Free
            }
            $inventory.inventory.systemInfo.disks += $diskInfo
            Write-Host "  OK Disque $($disk.Name): $([math]::Round($diskInfo.size/1GB, 2)) GB" -ForegroundColor Green
        }
    } catch {
        Write-Host "  Erreur lors de la collecte des disques: $_" -ForegroundColor Yellow
    }

    # GPU (optionnel, sans blocage)
    try {
        $gpuInfo = Get-CimInstance -ClassName Win32_VideoController -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($gpuInfo) {
            $inventory.inventory.systemInfo.gpu = @(
                @{
                    name = $gpuInfo.Name
                    memory = 0 # Non disponible sans blocage
                }
            )
            Write-Host "  OK GPU: $($gpuInfo.Name)" -ForegroundColor Green
        } else {
            Write-Host "  GPU non détecté" -ForegroundColor Yellow
        }
    } catch {
        Write-Host "  GPU non disponible" -ForegroundColor Yellow
    }
} catch {
    Write-Host "  Erreur lors de la collecte système: $_" -ForegroundColor Red
}

# ===============================
# 7. Windows OS (enrichi)
# ===============================
Write-Host "`nCollecte des informations Windows OS..." -ForegroundColor Yellow
try {
    $osInfo = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction SilentlyContinue
    if ($osInfo) {
        $inventory.inventory.systemInfo.windowsOS = @{
            caption = $osInfo.Caption
            version = $osInfo.Version
            buildNumber = $osInfo.BuildNumber
            servicePackMajorVersion = $osInfo.ServicePackMajorVersion
            servicePackMinorVersion = $osInfo.ServicePackMinorVersion
            osArchitecture = $osInfo.OSArchitecture
            serialNumber = $osInfo.SerialNumber
            installDate = $osInfo.InstallDate
            lastBootUpTime = $osInfo.LastBootUpTime
            windowsDirectory = $osInfo.WindowsDirectory
            systemDirectory = $osInfo.SystemDirectory
        }
        Write-Host "  OK Windows $($osInfo.Caption) Build $($osInfo.BuildNumber)" -ForegroundColor Green
    } else {
        Write-Host "  Informations Windows OS non disponibles" -ForegroundColor Yellow
    }
} catch {
    Write-Host "  Erreur lors de la collecte Windows OS: $_" -ForegroundColor Red
}

# ===============================
# 8. PowerShell (enrichi)
# ===============================
Write-Host "`nCollecte des informations PowerShell..." -ForegroundColor Yellow
try {
    $inventory.inventory.systemInfo.powerShell = @{
        version = $PSVersionTable.PSVersion.ToString()
        psVersion = $PSVersionTable.PSVersion
        psRemotingProtocolVersion = $PSVersionTable.PSRemotingProtocolVersion
        serializationVersion = $PSVersionTable.SerializationVersion
        wsManStackVersion = $PSVersionTable.WSManStackVersion
        edition = $PSVersionTable.PSEdition
        gitCommitId = $PSVersionTable.GitCommitId
        platform = $PSVersionTable.Platform
        clrVersion = $PSVersionTable.CLRVersion
    }
    Write-Host "  OK PowerShell $($PSVersionTable.PSVersion) ($($PSVersionTable.PSEdition))" -ForegroundColor Green
} catch {
    Write-Host "  Erreur lors de la collecte PowerShell: $_" -ForegroundColor Red
}

# ===============================
# 9. Configuration Roo
# ===============================
Write-Host "`nCollecte de la configuration Roo..." -ForegroundColor Yellow
try {
    $rooConfig = @{}

    # Lire le fichier modes.json
    $modesPath = "$RooConfigPath\settings\modes.json"
    if (Test-Path $modesPath) {
        $modesConfig = Get-Content $modesPath -Raw | ConvertFrom-Json
        $rooConfig.modes = @{
            count = $modesConfig.modes.Count
            defaultMode = $modesConfig.defaultMode
            modes = $modesConfig.modes | ForEach-Object {
                @{
                    slug = $_.slug
                    name = $_.name
                    description = $_.description
                    defaultModel = $_.defaultModel
                }
            }
        }
        Write-Host "  OK Modes Roo: $($modesConfig.modes.Count) modes" -ForegroundColor Green
    } else {
        Write-Host "  Fichier modes.json non trouvé" -ForegroundColor Yellow
    }

    # Lire le fichier settings.json principal
    $settingsPath = "$RooConfigPath\settings\settings.json"
    if (Test-Path $settingsPath) {
        $settingsConfig = Get-Content $settingsPath -Raw | ConvertFrom-Json
        $rooConfig.settings = @{
            defaultModel = $settingsConfig.defaultModel
            temperature = $settingsConfig.temperature
            maxTokens = $settingsConfig.maxTokens
        }
        Write-Host "  OK Settings Roo" -ForegroundColor Green
    } else {
        Write-Host "  Fichier settings.json non trouvé" -ForegroundColor Yellow
    }

    # #498: Lire model-configs.json pour détecter la dérive de profils
    $modelConfigsPath = "$RooExtensionsPath\roo-config\model-configs.json"
    if (Test-Path $modelConfigsPath) {
        $modelConfigs = Get-Content $modelConfigsPath -Raw | ConvertFrom-Json
        # Calculer un hash du fichier pour détecter les changements
        $modelConfigsHash = (Get-FileHash -Path $modelConfigsPath -Algorithm SHA256).Hash.Substring(0, 16)

        # Extraire les informations de profil (sans les clés API sensibles)
        $rooConfig.modelProfile = @{
            hash = $modelConfigsHash
            profiles = $modelConfigs.profiles | ForEach-Object { $_.name }
            apiConfigs = $modelConfigs.apiConfigs.PSObject.Properties.Name
            modeApiConfigs = $modelConfigs.modeApiConfigs
            profileThresholds = $modelConfigs.profileThresholds
            lastModified = (Get-Item $modelConfigsPath).LastWriteTimeUtc.ToString("o")
        }
        Write-Host "  OK Model Configs: $($modelConfigs.profiles.Count) profils, hash=$modelConfigsHash" -ForegroundColor Green
    } else {
        Write-Host "  Fichier model-configs.json non trouvé" -ForegroundColor Yellow
    }

    $inventory.inventory.rooConfig = $rooConfig
} catch {
    Write-Host "  Erreur lors de la collecte Roo: $_" -ForegroundColor Red
    $inventory.inventory.rooConfig = @{ status = "error"; error = $_.Exception.Message }
}

# ===============================
# 10. Configuration Claude
# ===============================
Write-Host "`nCollecte de la configuration Claude..." -ForegroundColor Yellow
try {
    $claudeConfig = @{}

    # Lire le fichier mcp_settings.json pour Claude
    if (Test-Path $McpSettingsPath) {
        $mcpSettings = Get-Content $McpSettingsPath -Raw | ConvertFrom-Json
        $claudeConfig.mcpSettings = @{
            mcpServersCount = $mcpSettings.mcpServers.PSObject.Properties.Count
            mcpServers = $mcpSettings.mcpServers.PSObject.Properties | ForEach-Object {
                @{
                    name = $_.Name
                    enabled = -not $_.Value.disabled
                    autoStart = $_.Value.autoStart
                }
            }
        }
        Write-Host "  OK MCP Settings: $($claudeConfig.mcpSettings.mcpServersCount) serveurs" -ForegroundColor Green
    } else {
        Write-Host "  Fichier mcp_settings.json non trouvé" -ForegroundColor Yellow
    }

    # Lire le fichier globalStorage de l'extension active (Roo ou Zoo — #3135)
    $claudeGlobalStoragePath = Get-GlobalStoragePath -Extension $ActiveExtension
    if (Test-Path $claudeGlobalStoragePath) {
        $claudeConfig.globalStoragePath = $claudeGlobalStoragePath
        Write-Host "  OK GlobalStorage ${ActiveExtension}: $claudeGlobalStoragePath" -ForegroundColor Green
    } else {
        Write-Host "  GlobalStorage ${ActiveExtension} non trouvé" -ForegroundColor Yellow
    }

    # Fichiers Claude Code (user-level)
    $claudeCodeDir = Join-Path $env:USERPROFILE ".claude"
    $claudeConfig.claudeCode = @{}

    # ~/.claude/CLAUDE.md (instructions globales utilisateur)
    $globalClaudeMd = Join-Path $claudeCodeDir "CLAUDE.md"
    if (Test-Path $globalClaudeMd) {
        $content = Get-Content $globalClaudeMd -Raw
        $claudeConfig.claudeCode.globalClaudeMd = @{
            exists = $true
            path = $globalClaudeMd
            sizeBytes = (Get-Item $globalClaudeMd).Length
            lines = ($content -split "`n").Count
            lastModified = (Get-Item $globalClaudeMd).LastWriteTime.ToString("yyyy-MM-dd HH:mm:ss")
        }
        Write-Host "  OK ~/.claude/CLAUDE.md: $($claudeConfig.claudeCode.globalClaudeMd.lines) lignes" -ForegroundColor Green
    } else {
        $claudeConfig.claudeCode.globalClaudeMd = @{ exists = $false }
        Write-Host "  ~/.claude/CLAUDE.md non trouvé" -ForegroundColor Yellow
    }

    # ~/.claude/settings.json (permissions, modèle, MCPs Claude)
    $claudeSettingsJson = Join-Path $claudeCodeDir "settings.json"
    if (Test-Path $claudeSettingsJson) {
        $settings = Get-Content $claudeSettingsJson -Raw | ConvertFrom-Json
        $claudeConfig.claudeCode.settingsJson = @{
            exists = $true
            path = $claudeSettingsJson
            defaultMode = $settings.permissions.defaultMode
            permissionMode = $settings.permissions.mode
            model = $settings.model
            mcpServers = if ($settings.mcpServers) { ($settings.mcpServers.PSObject.Properties | ForEach-Object { $_.Name }) } else { @() }
            allowRulesCount = if ($settings.permissions.allow) { $settings.permissions.allow.Count } else { 0 }
        }
        Write-Host "  OK ~/.claude/settings.json: mode=$($settings.permissions.mode), model=$($settings.model)" -ForegroundColor Green
    } else {
        $claudeConfig.claudeCode.settingsJson = @{ exists = $false }
        Write-Host "  ~/.claude/settings.json non trouvé" -ForegroundColor Yellow
    }

    # Projets Claude Code actifs (liste des slugs avec mémoire)
    $projectsDir = Join-Path $claudeCodeDir "projects"
    if (Test-Path $projectsDir) {
        $projects = Get-ChildItem -Path $projectsDir -Directory | ForEach-Object {
            $memoryDir = Join-Path $_.FullName "memory"
            $memoryMd = Join-Path $memoryDir "MEMORY.md"
            @{
                slug = $_.Name
                hasMemory = Test-Path $memoryMd
                memoryLines = if (Test-Path $memoryMd) { ((Get-Content $memoryMd -Raw) -split "`n").Count } else { 0 }
            }
        }
        $claudeConfig.claudeCode.projects = $projects
        Write-Host "  OK Projets Claude Code: $($projects.Count) projets" -ForegroundColor Green
    }

    $inventory.inventory.claudeConfig = $claudeConfig
} catch {
    Write-Host "  Erreur lors de la collecte Claude: $_" -ForegroundColor Red
    $inventory.inventory.claudeConfig = @{ status = "error"; error = $_.Exception.Message }
}

# ===============================
# 11. Variables d'environnement pertinentes
# ===============================
Write-Host "`nCollecte des variables d'environnement..." -ForegroundColor Yellow
try {
    $relevantEnvVars = @(
        "PATH",
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "TEMP",
        "TMP",
        "COMPUTERNAME",
        "USERNAME",
        "USERDOMAIN",
        "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS",
        "ROOSYNC_ROOT",
        "ROOSYNC_SHARED_PATH",
        "ROOSYNC_MACHINE_ID"
    )

    $envVars = @{}
    foreach ($varName in $relevantEnvVars) {
        $varValue = [System.Environment]::GetEnvironmentVariable($varName)
        if ($varValue) {
            $envVars[$varName] = $varValue
        }
    }

    $inventory.inventory.environmentVariables = $envVars
    Write-Host "  OK Variables d'environnement: $($envVars.Count) collectées" -ForegroundColor Green
} catch {
    Write-Host "  Erreur lors de la collecte des variables d'environnement: $_" -ForegroundColor Red
    $inventory.inventory.environmentVariables = @{ status = "error"; error = $_.Exception.Message }
}

# ===============================
# 12. VS Code Claude Settings (NOUVEAU #1746)
# ===============================
# #2307 (durcissement, review #4064 v2) : les args MCP sont des valeurs sans nom.
# Trois formes portent un secret et sont masquées avant publication :
#   1. flag qui NOMME un secret, sans '=' (--api-key, -token) -> l'arg ET le suivant ;
#   2. valeur qui mentionne key/token/secret/password/bearer/authorization (--api-key=X, headers) ;
#   3. URL à identifiants (https://user:pass@host).
function Hide-SecretLikeArgs {
    param([string[]]$ArgList)
    if (-not $ArgList) { return @() }
    $marker = 'key|token|secret|password|bearer|authorization'
    $flagNamesSecret = '^--?[\w-]*(key|token|secret|password|auth)[\w-]*$'
    $urlCreds = '://[^/@\s]+:[^/@\s]+@'
    $out = @()
    for ($i = 0; $i -lt $ArgList.Count; $i++) {
        $a = $ArgList[$i]
        if ($a -match $flagNamesSecret) {
            $out += '<redacted>'
            if ($i + 1 -lt $ArgList.Count) { $i++; $out += '<redacted>' }
            continue
        }
        if ($a -match $marker -or $a -match $urlCreds) { $out += '<redacted>'; continue }
        $out += $a
    }
    return @($out)
}

Write-Host "`nCollecte des paramètres VS Code Claude..." -ForegroundColor Yellow
try {
    $vscodeConfig = @{}

    # ~/.claude.json (configuration MCP Claude Code - niveau utilisateur)
    $claudeJsonPath = Join-Path $env:USERPROFILE ".claude.json"
    if (Test-Path $claudeJsonPath) {
        $claudeJsonContent = Get-Content $claudeJsonPath -Raw | ConvertFrom-Json
        $mcpServersList = if ($claudeJsonContent.mcpServers) {
            ($claudeJsonContent.mcpServers.PSObject.Properties | ForEach-Object {
                @{
                    name = $_.Name
                    command = $_.Value.command
                    args = if ($_.Value.args) { Hide-SecretLikeArgs $_.Value.args } else { @() }
                    env = if ($_.Value.env) { $_.Value.env.PSObject.Properties.Name } else { @() }
                }
            })
        } else { @() }

        $vscodeConfig.claudeJson = @{
            exists = $true
            path = $claudeJsonPath
            mcpServersCount = $mcpServersList.Count
            mcpServers = $mcpServersList
        }
        Write-Host "  OK ~/.claude.json: $($mcpServersList.Count) MCPs" -ForegroundColor Green
    } else {
        $vscodeConfig.claudeJson = @{ exists = $false }
        Write-Host "  ~/.claude.json non trouvé" -ForegroundColor Yellow
    }

    # Workspace settings (dans le workspace actuel)
    $workspaceSettingsPath = Join-Path $RooExtensionsPath ".claude.json"
    if (Test-Path $workspaceSettingsPath) {
        $workspaceSettingsContent = Get-Content $workspaceSettingsPath -Raw | ConvertFrom-Json
        $workspaceMcpList = if ($workspaceSettingsContent.mcpServers) {
            ($workspaceSettingsContent.mcpServers.PSObject.Properties | ForEach-Object {
                @{
                    name = $_.Name
                    command = $_.Value.command
                    args = if ($_.Value.args) { Hide-SecretLikeArgs $_.Value.args } else { @() }
                }
            })
        } else { @() }

        $vscodeConfig.workspaceSettings = @{
            exists = $true
            path = $workspaceSettingsPath
            mcpServersCount = $workspaceMcpList.Count
            mcpServers = $workspaceMcpList
        }
        Write-Host "  OK .claude.json (workspace): $($workspaceMcpList.Count) MCPs" -ForegroundColor Green
    } else {
        $vscodeConfig.workspaceSettings = @{ exists = $false }
        Write-Host "  .claude.json (workspace) non trouvé" -ForegroundColor Yellow
    }

    $inventory.inventory.vscodeConfig = $vscodeConfig
} catch {
    Write-Host "  Erreur lors de la collecte VS Code: $_" -ForegroundColor Red
    $inventory.inventory.vscodeConfig = @{ status = "error"; error = $_.Exception.Message }
}

# ===============================
# 13. WSL Distros (NOUVEAU #1746)
# ===============================
Write-Host "`nCollecte des distributions WSL..." -ForegroundColor Yellow
try {
    $wslDistros = @()
    try {
        $wslList = wsl --list --verbose 2>$null
        if ($LASTEXITCODE -eq 0 -and $wslList) {
            $lines = $wslList -split "`n"
            foreach ($line in $lines) {
                if ($line -match '^\s*([a-zA-Z0-9_-]+)\s+(Default|Stopped|Running)\s+(\d+)?\s*(.+)?$') {
                    $wslDistros += @{
                        name = $matches[1]
                        state = $matches[2]
                        version = if ($matches[3]) { $matches[3] } else { "Unknown" }
                        path = if ($matches[4]) { $matches[4].Trim() } else { "Unknown" }
                    }
                }
            }
            Write-Host "  OK WSL: $($wslDistros.Count) distributions" -ForegroundColor Green
        } else {
            Write-Host "  WSL non disponible ou aucune distribution" -ForegroundColor Yellow
        }
    } catch {
        Write-Host "  WSL non disponible" -ForegroundColor Yellow
    }
    $inventory.inventory.wslDistros = $wslDistros
} catch {
    Write-Host "  Erreur lors de la collecte WSL: $_" -ForegroundColor Red
    $inventory.inventory.wslDistros = @()
}

# ===============================
# 14. Docker Engine Details (NOUVEAU #1746)
# ===============================
Write-Host "`nCollecte des détails Docker Engine..." -ForegroundColor Yellow
try {
    $dockerDetails = @{}

    # Vérifier si Docker est disponible
    $dockerAvailable = $false
    try {
        $null = docker --version 2>$null
        if ($LASTEXITCODE -eq 0) { $dockerAvailable = $true }
    } catch { }

    if ($dockerAvailable) {
        # Containers
        try {
            $containers = docker ps --all --format "{{.ID}}|{{.Names}}|{{.Status}}|{{.Image}}" 2>$null
            if ($containers) {
                $containerList = ($containers -split "`n" | Where-Object { $_ -match '\|' } | ForEach-Object {
                    $parts = $_ -split '\|'
                    @{
                        id = $parts[0].Substring(0, [Math]::Min(12, $parts[0].Length))
                        name = if ($parts[1]) { $parts[1] } else { "none" }
                        status = if ($parts[2]) { $parts[2] } else { "unknown" }
                        image = if ($parts[3]) { $parts[3] } else { "unknown" }
                    }
                })
                $dockerDetails.containers = @{
                    total = $containerList.Count
                    running = ($containerList | Where-Object { $_.status -like 'Up*' }).Count
                    list = $containerList
                }
                Write-Host "  OK Containers: $($containerList.Count) total" -ForegroundColor Green
            }
        } catch {
            Write-Host "  Erreur containers: $_" -ForegroundColor Yellow
        }

        # Images
        try {
            $images = docker images --format "{{.Repository}}:{{.Tag}}|{{.Size}}|{{.CreatedAt}}" 2>$null
            if ($images) {
                $imageList = ($images -split "`n" | Where-Object { $_ -match '\|' } | ForEach-Object {
                    $parts = $_ -split '\|', 3
                    @{
                        name = $parts[0]
                        size = if ($parts[1]) { $parts[1] } else { "unknown" }
                        created = if ($parts[2]) { $parts[2] } else { "unknown" }
                    }
                })
                $dockerDetails.images = @{
                    total = $imageList.Count
                    list = $imageList
                }
                Write-Host "  OK Images: $($imageList.Count) total" -ForegroundColor Green
            }
        } catch {
            Write-Host "  Erreur images: $_" -ForegroundColor Yellow
        }

        # Volumes
        try {
            $volumes = docker volume ls --format "{{.Name}}|{{.Driver}}|{{.Mountpoint}}" 2>$null
            if ($volumes) {
                $volumeList = ($volumes -split "`n" | Where-Object { $_ -match '\|' } | ForEach-Object {
                    $parts = $_ -split '\|'
                    @{
                        name = $parts[0]
                        driver = if ($parts[1]) { $parts[1] } else { "local" }
                        mountpoint = if ($parts[2]) { $parts[2] } else { "unknown" }
                    }
                })
                $dockerDetails.volumes = @{
                    total = $volumeList.Count
                    list = $volumeList
                }
                Write-Host "  OK Volumes: $($volumeList.Count) total" -ForegroundColor Green
            }
        } catch {
            Write-Host "  Erreur volumes: $_" -ForegroundColor Yellow
        }
    } else {
        $dockerDetails.status = "unavailable"
        Write-Host "  Docker non disponible" -ForegroundColor Yellow
    }

    $inventory.inventory.dockerDetails = $dockerDetails
} catch {
    Write-Host "  Erreur lors de la collecte Docker: $_" -ForegroundColor Red
    $inventory.inventory.dockerDetails = @{ status = "error"; error = $_.Exception.Message }
}

# ===============================
# 15. Python Virtual Environments (NOUVEAU #1746)
# ===============================
Write-Host "`nCollecte des environnements Python virtuels..." -ForegroundColor Yellow
try {
    $pythonEnvs = @{
        conda = @()
        venv = @()
    }

    # Conda environments
    try {
        $condaPath = Get-Command conda -ErrorAction SilentlyContinue
        if ($condaPath) {
            $condaEnvs = conda env list 2>$null
            if ($condaEnvs) {
                $envList = ($condaEnvs -split "`n" | Where-Object { $_ -notmatch '^#' -and $_ -match '\S' } | ForEach-Object {
                    $parts = $_ -split '\s+', 3
                    @{
                        name = if ($parts[0]) { $parts[0] } else { "base" }
                        path = if ($parts[1] -and $parts[1] -ne '*') { $parts[1] } else { "unknown" }
                    }
                })
                $pythonEnvs.conda = $envList
                Write-Host "  OK Conda: $($envList.Count) environnements" -ForegroundColor Green
            }
        } else {
            Write-Host "  Conda non trouvé" -ForegroundColor Gray
        }
    } catch {
        Write-Host "  Conda non disponible" -ForegroundColor Gray
    }

    # Common venv locations
    $venvPaths = @(
        (Join-Path $RooExtensionsPath "venv"),
        (Join-Path $RooExtensionsPath ".venv"),
        (Join-Path $env:USERPROFILE "virtualenvs")
    )

    $venvList = @()
    foreach ($venvPath in $venvPaths) {
        if (Test-Path $venvPath) {
            $pythonExe = Join-Path $venvPath "Scripts/python.exe"
            if (Test-Path $pythonExe) {
                try {
                    $version = & $pythonExe --version 2>$null
                    $venvList += @{
                        path = $venvPath
                        pythonVersion = if ($version) { $version.Trim() } else { "unknown" }
                    }
                } catch {
                    $venvList += @{
                        path = $venvPath
                        pythonVersion = "error"
                    }
                }
            }
        }
    }

    if ($venvList.Count -gt 0) {
        $pythonEnvs.venv = $venvList
        Write-Host "  OK Venv: $($venvList.Count) trouvés" -ForegroundColor Green
    } else {
        Write-Host "  Aucun venv trouvé" -ForegroundColor Gray
    }

    $inventory.inventory.pythonEnvs = $pythonEnvs
} catch {
    Write-Host "  Erreur lors de la collecte Python: $_" -ForegroundColor Red
    $inventory.inventory.pythonEnvs = @{ conda = @(); venv = @() }
}

# ===============================
# 16. Windows Critical Services (NOUVEAU #1746)
# ===============================
Write-Host "`nCollecte des services Windows critiques..." -ForegroundColor Yellow
try {
    $criticalServices = @(
        # #3975: noms de SERVICE réels — "Docker Desktop Service" est un
        # DisplayName, Get-Service -Name ne le matchait jamais (Docker absent
        # de windowsServices sur toute la flotte sans erreur visible) ;
        # "com.docker.backend" est un process, pas un service.
        "com.docker.service",
        "WSL",
        "wslservice",
        "LxssManager",
        "vmcompute",
        "VirtualDisk",
        "nvsvc", # NVIDIA Display Service
        "NvContainerLocalSystem", # NVIDIA Container
        "Schedule", # Task Scheduler
        "W32Time" # Windows Time
    )

    $servicesList = @()
    foreach ($serviceName in $criticalServices) {
        try {
            $service = Get-Service -Name $serviceName -ErrorAction SilentlyContinue
            if ($service) {
                $servicesList += @{
                    name = $service.Name
                    displayName = $service.DisplayName
                    status = $service.Status.ToString()
                    startType = (Get-Service $serviceName -ErrorAction SilentlyContinue | ForEach-Object {
                        try {
                            $wmi = Get-WmiObject -Class Win32_Service -Filter "Name='$serviceName'" -ErrorAction SilentlyContinue
                            if ($wmi) { $wmi.StartMode } else { "Unknown" }
                        } catch { "Unknown" }
                    })
                }
            }
        } catch {
            # Service non trouvé, ignorer
        }
    }

    if ($servicesList.Count -gt 0) {
        Write-Host "  OK Services: $($servicesList.Count) trouvés" -ForegroundColor Green
    } else {
        Write-Host "  Aucun service critique trouvé" -ForegroundColor Gray
    }

    $inventory.inventory.windowsServices = $servicesList
} catch {
    Write-Host "  Erreur lors de la collecte services: $_" -ForegroundColor Red
    $inventory.inventory.windowsServices = @()
}

# ===============================
# 17. GPU nvidia-smi Details (NOUVEAU #1746)
# ===============================
Write-Host "`nCollecte des détails GPU (nvidia-smi)..." -ForegroundColor Yellow
try {
    $gpuDetails = @()

    # Essayer nvidia-smi si disponible
    try {
        $nvidiaSmi = nvidia-smi --query-gpu=name,memory.total,memory.free,memory.used,driver_version,temperature.gpu --format=csv,noheader,nounits 2>$null
        if ($LASTEXITCODE -eq 0 -and $nvidiaSmi) {
            $lines = $nvidiaSmi -split "`n"
            $gpuIndex = 0
            foreach ($line in $lines) {
                if ($line -match '^"?(.+?)?",(\d+),(\d+),(\d+),"?([\d.]+)"?,(\d+)') {
                    $gpuDetails += @{
                        index = $gpuIndex
                        name = $matches[1].Trim()
                        memoryTotal = [int]$matches[2] # MB
                        memoryFree = [int]$matches[3] # MB
                        memoryUsed = [int]$matches[4] # MB
                        driverVersion = $matches[5]
                        temperature = [int]$matches[6]
                        source = "nvidia-smi"
                    }
                    $gpuIndex++
                }
            }
            Write-Host "  OK nvidia-smi: $($gpuDetails.Count) GPU(s)" -ForegroundColor Green
        } else {
            Write-Host "  nvidia-smi non disponible ou pas de GPU NVIDIA" -ForegroundColor Gray
        }
    } catch {
        Write-Host "  nvidia-smi non disponible" -ForegroundColor Gray
    }

    # Fallback vers WMI si nvidia-smi n'a rien retourné
    if ($gpuDetails.Count -eq 0) {
        $wmiGpu = Get-CimInstance -ClassName Win32_VideoController -ErrorAction SilentlyContinue
        if ($wmiGpu) {
            $wmiGpu | ForEach-Object {
                $gpuDetails += @{
                    index = $gpuDetails.Count
                    name = $_.Name
                    memoryTotal = 0 # Non disponible via WMI
                    memoryFree = 0
                    memoryUsed = 0
                    driverVersion = $_.DriverVersion
                    temperature = 0 # Non disponible via WMI
                    source = "WMI"
                }
            }
            Write-Host "  OK WMI fallback: $($gpuDetails.Count) GPU(s)" -ForegroundColor Green
        }
    }

    $inventory.inventory.gpuDetails = $gpuDetails
} catch {
    Write-Host "  Erreur lors de la collecte GPU: $_" -ForegroundColor Red
    $inventory.inventory.gpuDetails = @()
}

# ===============================
# 18. Listening Ports (NOUVEAU #1746)
# ===============================
Write-Host "`nCollecte des ports d'écoute..." -ForegroundColor Yellow
try {
    $listeningPorts = @()

    # Ports TCP en écoute
    try {
        $tcpPorts = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $_ -ne $null }
        foreach ($port in $tcpPorts) {
            $processName = "unknown"
            try {
                $process = Get-Process -Id $port.OwningProcess -ErrorAction SilentlyContinue
                if ($process) { $processName = $process.ProcessName }
            } catch { }

            $listeningPorts += @{
                protocol = "TCP"
                localAddress = $port.LocalAddress
                localPort = $port.LocalPort
                state = $port.State
                processName = $processName
                processId = $port.OwningProcess
            }
        }
        Write-Host "  OK TCP: $($listeningPorts.Count) ports d'écoute" -ForegroundColor Green
    } catch {
        Write-Host "  Erreur Get-NetTCPConnection: $_" -ForegroundColor Yellow
    }

    # Ports UDP (optionnel, sans bloquer)
    try {
        $udpPorts = Get-NetUDPEndpoint -ErrorAction SilentlyContinue | Where-Object { $_ -ne $null }
        foreach ($port in $udpPorts) {
            $processName = "unknown"
            try {
                $process = Get-Process -Id $port.OwningProcess -ErrorAction SilentlyContinue
                if ($process) { $processName = $process.ProcessName }
            } catch { }

            $listeningPorts += @{
                protocol = "UDP"
                localAddress = $port.LocalAddress
                localPort = $port.LocalPort
                state = "Listening"
                processName = $processName
                processId = $port.OwningProcess
            }
        }
        Write-Host "  OK UDP: ports ajoutés" -ForegroundColor Green
    } catch {
        Write-Host "  Erreur Get-NetUDPEndpoint: $_" -ForegroundColor Yellow
    }

    $inventory.inventory.listeningPorts = $listeningPorts
} catch {
    Write-Host "  Erreur lors de la collecte ports: $_" -ForegroundColor Red
    $inventory.inventory.listeningPorts = @()
}

# ===============================
# #5350 : redemarrages lances par Windows Update (evenements 1074)
# Non sensible : heure, processus et code motif ; jamais le compte utilisateur.
# ===============================
function Get-WindowsUpdateRestarts {
    param([int]$Days = 30)
    $result = @{ windowDays = $Days; readable = $true; events = @() }
    try {
        $raw = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; Id = 1074; StartTime = (Get-Date).AddDays(-$Days) } -ErrorAction Stop)
    } catch {
        # "Aucun evenement" est une reponse ; tout autre echec = journal illisible, jamais un zero.
        if ($_.FullyQualifiedErrorId -notlike 'NoMatchingEventsFound*') {
            $result.readable = $false
            $result.error = $_.Exception.Message
        }
        $raw = @()
    }
    # Get-WinEvent rend les plus recents d'abord : events[0] est le dernier redemarrage. Ne pas
    # ajouter -Oldest a la requete 1074.
    foreach ($evt in $raw) {
        # Chemin complet ou nom seul.
        if ([string]$evt.Properties[0].Value -notmatch '(?:^|\\)(MoUsoCoreWorker|TrustedInstaller)\.exe') { continue }
        $result.events += @{
            timeUtc = $evt.TimeCreated.ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
            process = "$($Matches[1]).exe"
            reasonCode = [string]$evt.Properties[3].Value
        }
    }
    # Un journal plus court que la fenetre ne prouve pas "aucun redemarrage sur N jours".
    if ($result.readable) {
        $oldest = Get-WinEvent -LogName System -MaxEvents 1 -Oldest -ErrorAction SilentlyContinue
        if ($oldest) { $result.logStartsUtc = $oldest.TimeCreated.ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ") }
    }
    return $result
}

# ===============================
# 18bis. Boot Resilience (NOUVEAU #3975)
# Non sensible : aucun nom d'utilisateur, aucun secret.
# Constat fondateur 01/10/2026 : reboot WU po-2025 -> Docker non reparti ->
# hub .50:3000 mort 5h30, invisible de l'inventaire RSM.
# ===============================
Write-Host "`nCollecte bootResilience (autostart Docker, taches planifiees, autologon, politique WU)..." -ForegroundColor Yellow
try {
    $bootResilience = @{
        collectedAt = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ss.fffZ")
        scheduledTasks = @()
    }

    # Service Docker engine (le vrai nom est com.docker.service — "Docker
    # Desktop Service" est un DisplayName, Get-Service -Name ne le matche pas)
    $dockerSvc = Get-CimInstance Win32_Service -Filter "Name='com.docker.service'" -ErrorAction SilentlyContinue
    if ($dockerSvc) {
        $bootResilience.dockerService = @{
            name = "com.docker.service"
            status = [string]$dockerSvc.State
            startType = [string]$dockerSvc.StartMode
        }
    }

    # Taches planifiees liees a Docker (Auto-Start, Watchdog-Docker-*, Claudish...)
    Get-ScheduledTask -ErrorAction SilentlyContinue | Where-Object { $_.TaskName -like "*Docker*" } | ForEach-Object {
        $taskInfo = $_ | Get-ScheduledTaskInfo -ErrorAction SilentlyContinue
        $taskEntry = @{
            name = [string]$_.TaskName
            state = [string]$_.State
        }
        if ($taskInfo) {
            # LastRunTime sentinelle < 2000 = jamais executee (cas po-2025 : LastRun 1999)
            if ($taskInfo.LastRunTime -and $taskInfo.LastRunTime.Year -ge 2000) {
                $taskEntry.lastRunTime = $taskInfo.LastRunTime.ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
            } else {
                $taskEntry.lastRunTime = $null
            }
            $taskEntry.lastTaskResult = [int]$taskInfo.LastTaskResult
        }
        $bootResilience.scheduledTasks += $taskEntry
    }

    # Docker Desktop "start when you sign in" (cle Run HKCU)
    $runKey = Get-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -ErrorAction SilentlyContinue
    if ($runKey -and $runKey.PSObject.Properties["Docker Desktop"]) {
        $bootResilience.dockerDesktopAutoStart = @{ enabled = $true }
    } else {
        $bootResilience.dockerDesktopAutoStart = @{ enabled = $false }
    }

    # Autologon — flag seul, JAMAIS le username (non-nominatif)
    $winlogon = Get-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon" -ErrorAction SilentlyContinue
    if ($winlogon -and $winlogon.AutoAdminLogon -eq "1") {
        $bootResilience.autoLogon = @{ enabled = $true }
    } else {
        $bootResilience.autoLogon = @{ enabled = $false }
    }

    # Politique Windows Update de reboot automatique
    $wuAu = Get-ItemProperty -Path "HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU" -ErrorAction SilentlyContinue
    $wuBlock = @{ policyKeyPresent = [bool]$wuAu }
    if ($wuAu -and $null -ne $wuAu.NoAutoRebootWithLoggedOnUsers) {
        $wuBlock.noAutoRebootWithLoggedOnUsers = [int]$wuAu.NoAutoRebootWithLoggedOnUsers
    } else {
        $wuBlock.noAutoRebootWithLoggedOnUsers = $null
    }
    # #5350 : la cle seule n'empeche pas les redemarrages ; relever le reste du reglage
    # (null = valeur absente) et les redemarrages reellement lances.
    $wuBlock.auOptions = $null
    if ($wuAu -and $null -ne $wuAu.AUOptions) { $wuBlock.auOptions = [int]$wuAu.AUOptions }
    $wuUx = Get-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings" -ErrorAction SilentlyContinue
    $wuBlock.activeHoursStart = $null
    $wuBlock.activeHoursEnd = $null
    if ($wuUx -and $null -ne $wuUx.ActiveHoursStart) { $wuBlock.activeHoursStart = [int]$wuUx.ActiveHoursStart }
    if ($wuUx -and $null -ne $wuUx.ActiveHoursEnd) { $wuBlock.activeHoursEnd = [int]$wuUx.ActiveHoursEnd }
    $wuBlock.automaticRestarts = Get-WindowsUpdateRestarts -Days 30
    if (-not $wuBlock.automaticRestarts.readable) {
        Write-Warning "Journal System illisible : redemarrages Windows Update non mesures"
    } elseif ($wuBlock.automaticRestarts.events.Count -gt 0) {
        Write-Warning "Windows Update a redemarre cette machine : $($wuBlock.automaticRestarts.events.Count) evenement(s) 1074 sur 30 jours, dernier $($wuBlock.automaticRestarts.events[0].timeUtc)"
    }
    $bootResilience.windowsUpdate = $wuBlock

    $inventory.inventory.bootResilience = $bootResilience
    $dockerTasksCount = $bootResilience.scheduledTasks.Count
    Write-Host "  OK bootResilience: dockerService=$($bootResilience.dockerService.status)/$($bootResilience.dockerService.startType) taches=$dockerTasksCount" -ForegroundColor Green
} catch {
    Write-Host "  Erreur lors de la collecte bootResilience: $_" -ForegroundColor Red
}

# ===============================
# 19. Sauvegarde de l'inventaire
# ===============================
Write-Host "`nSauvegarde de l'inventaire..." -ForegroundColor Yellow

try {
    $outputDir = Split-Path -Parent $OutputPath
    if (-not (Test-Path $outputDir)) {
        Write-Host "  Création du répertoire: $outputDir" -ForegroundColor Gray
        New-Item -ItemType Directory -Path $outputDir -Force | Out-Null
    }

    Write-Host "  Sérialisation JSON en cours..." -ForegroundColor Gray
    $stopwatch = [System.Diagnostics.Stopwatch]::StartNew()

    # CORRECTION SDDD v1.1: Réduire la profondeur de sérialisation et utiliser -Compress
    # -Depth 99 désactive la limite de profondeur pour inclure la structure complète
    # -Compress réduit la taille du fichier et accélère l'écriture
    $inventory | ConvertTo-Json -Depth 99 -Compress | Set-Content -Path $OutputPath -Encoding UTF8

    $stopwatch.Stop()
    Write-Host "  Sérialisation terminée en $($stopwatch.ElapsedMilliseconds)ms" -ForegroundColor Green

    Write-Host "`nInventaire sauvegarde: $OutputPath" -ForegroundColor Green
    Write-Host "`nResume (format allege 'Ecuries d'Augias'):" -ForegroundColor Cyan
    Write-Host "  - Serveurs MCP: $($inventory.inventory.mcpServers.Count)" -ForegroundColor White
    Write-Host "  - Modes Roo: $($inventory.inventory.rooModes.Count)" -ForegroundColor White
    Write-Host "  - Outils verifies: $($inventory.inventory.tools.Keys.Count)" -ForegroundColor White
    Write-Host "  (specs et scripts exclus pour alleger l'inventaire)" -ForegroundColor Gray

    return $OutputPath
} catch {
    $stopwatch.Stop()
    Write-Host "`nERREUR lors de la sauvegarde: $_" -ForegroundColor Red
    Write-Host "Chemin cible: $OutputPath" -ForegroundColor Yellow
    Write-Host "Temps écoulé avant erreur: $($stopwatch.ElapsedMilliseconds)ms" -ForegroundColor Yellow
    Write-Host "Vérifiez que le chemin est accessible et que vous avez les droits d'écriture." -ForegroundColor Yellow
    exit 1
}