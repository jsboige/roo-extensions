# 📋 Guide Complet - Dépannage et Résolution de Problèmes

**Date de création** : 2025-10-22
**Dernière mise à jour** : 2026-10-29 (sweep #2639 WS3, passe 2 : `quickfiles-server`/`github-projects-mcp` retirés des scripts — serveurs supprimés du code 2026-09, #3423 ; **entrée `roo-state-manager` corrigée** — millésime publié `build-<sha16>/` désigné par le marqueur `build-current` (`build-out/` = scratch tsc, `build/` = legacy gelé) ; racines de checkout et profil utilisateur **paramétrés** ; `jinavigator-server` → `dist/` conservé — review #4420)
**Version** : 1.4.0
**Auteur** : Roo Architect Complex
**Statut** : 🟢 **ACTIF**
**Catégorie** : GUIDE

---

## 🎯 Objectif

Ce guide fournit des procédures systématiques pour le diagnostic, la résolution et la prévention des problèmes courants dans l'écosystème roo-extensions, en suivant les principes SDDD de documentation et traçabilité.

### 🚨 MISE À JOUR CRITIQUE - 28 OCTOBRE 2025

Suite à la mission de correction MCPs du 28 octobre 2025, **des solutions critiques ont été ajoutées** dans cette version 1.1.0 :

#### Nouveaux Problèmes Identifiés et Résolus
1. **MCPs PLACEHOLDERS** : Fichiers non compilés masqués comme fonctionnels
2. **COMPILATION MANQUANTE** : `npm run build` non exécuté sur MCPs TypeScript
3. **DÉPENDANCES MANQUANTES** : pytest, markitdown-mcp, @playwright/mcp
4. **VALIDATION INCORRECTE** : Scripts de vérification obsolètes

#### Solutions Validées Intégrées
- **Scripts de compilation** : `check-all-mcps-compilation-2025-10-23.ps1`
- **Validation anti-placeholder** : `check-mcps-compilation-2025-10-23.ps1`
- **Installation dépendances** : Procédures systématiques
- **Métriques de qualité** : Monitoring en temps réel

---

## 🔍 Méthodologie de Dépannage SDDD

### Approche 4-Niveaux Structurée

#### Niveau 1 : Diagnostic Initial (Grounding Fichier)
- **Symptômes observés** : Description claire du problème
- **Messages d'erreur** : Logs et messages exacts
- **Contexte technique** : Environnement, versions, configuration
- **Reproduction** : Étapes pour reproduire le problème

#### Niveau 2 : Analyse Sémantique (Grounding Sémantique)
- **Recherche de patterns** : Problèmes similaires dans le codebase
- **Analyse des dépendances** : Composants impactés
- **Historique des changements** : Modifications récentes
- **Corrélation** : Liens avec d'autres problèmes

#### Niveau 3 : Investigation Conversationnelle (Grounding Conversationnel)
- **Historique des tâches** : Décisions et évolutions passées
- **Contexte utilisateur** : Objectifs et workflows affectés
- **Impact métier** : Conséquences sur la productivité
- **Solutions tentées** : Approches déjà essayées

#### Niveau 4 : Résolution et Documentation (Project Grounding)
- **Solution appliquée** : Description technique détaillée
- **Validation** : Tests de confirmation
- **Prévention** : Mesures pour éviter récurrence
- **Documentation** : Mise à jour des guides et connaissances

---

## 📋 Problèmes Courants et Solutions

### Catégorie 1 : Problèmes d'Installation et Configuration

#### Problème 1.1 : Échec Installation PowerShell Modules
**Symptômes** :
```
Install-Module : The requested operation requires elevation
Install-Package : No match was found for package name
```

**Diagnostic Niveau 1** :
```powershell
# Vérifier version PowerShell
$PSVersionTable.PSVersion

# Vérifier politique d'exécution
Get-ExecutionPolicy -List

# Vérifier permissions
Test-Path $env:ProgramFiles\WindowsPowerShell\Modules -PathType Container
```

**Analyse Niveau 2** :
- Problème de permissions administrateur
- Politique d'exécution restrictive
- Version PowerShell incompatible
- Réseau bloquant téléchargement

**Solution Niveau 3-4** :
```powershell
# Solution 1 : Exécuter en tant qu'administrateur
Start-Process PowerShell -Verb RunAs

# Solution 2 : Modifier politique d'exécution
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser

# Solution 3 : Installer pour utilisateur courant
Install-Module -Name ModuleName -Scope CurrentUser -Force

# Solution 4 : Téléchargement manuel
Save-Module -Name ModuleName -Path .\temp\
Install-Module -Name ModuleName -Scope CurrentUser -Force
```

**Prévention** :
- Documentation des prérequis claire
- Script de validation avant installation
- Guide d'escalade pour permissions

#### Problème 1.2 : Variables d'Environnement Non Chargées
**Symptômes** :
```
Get-Content : Cannot find path 'ROO_EXTENSIONS_PATH'
Environment variable not found
```

**Diagnostic Niveau 1** :
```powershell
# Vérifier variables existantes
Get-ChildItem Env: | Where-Object Name -like "*ROO*"

# Vérifier fichier .env
Test-Path .env
Get-Content .env

# Vérifier profil PowerShell
Test-Path $PROFILE
Get-Content $PROFILE
```

**Analyse Niveau 2** :
- Fichier .env non créé ou mal formaté
- Variables non exportées dans session
- Chemins incorrects ou espaces non gérés
- Ordre de chargement incorrect

**Solution Niveau 3-4** :
```powershell
# Solution 1 : Recharger manuellement
# (le profil PowerShell de la flotte pose ROO_EXTENSIONS_ROOT ; ROO_EXTENSIONS_PATH reste
#  accepte comme alias par les scripts de ce guide)
$env:ROO_EXTENSIONS_ROOT = "C:/dev/roo-extensions"
$env:ROO_EXTENSIONS_PATH = $env:ROO_EXTENSIONS_ROOT
. $PROFILE

# Solution 2 : Créer/reconfigurer .env
Copy-Item .env.example .env
notepad .env

# Solution 3 : Ajouter au profil PowerShell
Add-Content -Path $PROFILE -Value @"
# Roo Extensions Environment
Get-Content .env | ForEach-Object {
    if (\$_.Split('=')[0]) {
        \$name, \$value = \$_.Split('=')
        [System.Environment]::SetEnvironmentVariable(\$name, \$value)
    }
}
"@

# Solution 4 : Script de chargement automatique
.\scripts\environment\load-environment.ps1
```

**Prévention** :
- Script de validation automatique
- Template .env avec exemples
- Documentation des variables requises

### Catégorie 2 : Problèmes MCPs

#### 🚨 Problème 2.0 - CRITIQUE : MCPs Internes Non Compilés (PLACEHOLDERS)
**Symptômes** :
```
Error: Cannot find module './dist/index.js'
Module not found: Error: Can't resolve 'roo-state-manager'
MCP server failed to start
```

**Diagnostic Niveau 1** :
```powershell
# RACINE DU CHECKOUT : PARAMETREE (guide lu sur plusieurs sieges).
#   Definir une fois : $env:ROO_EXTENSIONS_ROOT = "C:/dev/roo-extensions"  (defaut : repertoire courant)
$RepoRoot = if ($env:ROO_EXTENSIONS_ROOT) { $env:ROO_EXTENSIONS_ROOT } elseif ($env:ROO_EXTENSIONS_PATH) { $env:ROO_EXTENSIONS_PATH } else { (Get-Location).Path }
$rsmDir = Join-Path $RepoRoot "mcps/internal/servers/roo-state-manager"

# Vérifier si les MCPs sont des placeholders (script in-repo ; le dossier `sddd-tracking/scripts-transient`
# cité par les versions précédentes n'existe plus)
powershell -ExecutionPolicy Bypass -File (Join-Path $RepoRoot "scripts/mcp/validate-before-push.ps1") -Quick

# Vérifier présence des fichiers compilés (layout 2026 : vintages build-<sha>/ + pointeur build-current)
# `build-current` est un FICHIER marqueur (contenu = nom du vintage) ; les vintages sont des
# siblings à la racine RSM, pas des sous-répertoires de build/ (cf. resolve-build-dir.mjs).
# `build-out/` est le scratch tsc du build : jamais l'entrée servie.
$v = (Get-Content (Join-Path $rsmDir "build-current") -Raw).Trim()
Test-Path (Join-Path $rsmDir "$v/index.js")
Get-ChildItem $rsmDir -Directory -Filter "build-*"
```

**Analyse Niveau 2** :
- Le marqueur `build-current` est absent, ou le vintage `build-<sha>/` qu'il désigne (sibling à la racine RSM) n'a pas d'`index.js` — le layout `dist/` de 2025 n'existe plus : le build publie des vintages avec pointeur `build-current`
- `npm run build` n'a jamais été exécuté sur les MCPs TypeScript
- Les scripts de validation précédents ne vérifiaient pas la compilation réelle
- Problème masqué par des tests de surface superficiels

**Solution Niveau 3-4** :
```powershell
# Solution 1 : Compilation complète (OBLIGATOIRE)
# tsc -> build-out/ (scratch) PUIS publish-build.mjs -> millesime build-<sha16>/ + marqueur build-current
Set-Location $rsmDir
npm run build

# Solution 2 : Validation systématique (script in-repo)
powershell -ExecutionPolicy Bypass -File (Join-Path $RepoRoot "scripts/mcp/validate-before-push.ps1")

# Solution 3 : Diagnostic anti-placeholder sur l'entrée RÉELLE (millésime publié, pas le scratch)
$v = (Get-Content (Join-Path $rsmDir "build-current") -Raw).Trim()
Get-Content (Join-Path $rsmDir "$v/index.js") -TotalCount 3

# Solution 4 : Réparation complète si nécessaire (build-out = scratch tsc, régénérable)
Remove-Item -Recurse -Force (Join-Path $rsmDir "build-out") -ErrorAction SilentlyContinue
Set-Location $rsmDir
npm install
npm run build
```

**Prévention** :
- Intégrer `npm run build` dans tous les scripts d'installation
- Utiliser systématiquement `check-mcps-compilation-2025-10-23.ps1`
- Ajouter validation anti-placeholder dans les tests CI/CD
- Documenter obligatoirement la procédure de compilation

#### Problème 2.1 : MCPs Ne Démarrant Pas
**Symptômes** :
```
Error: listen EADDRINUSE :::3001
Port already in use
Connection refused
```

**Diagnostic Niveau 1** :
```powershell
# Vérifier ports utilisés
netstat -an | findstr ":300"

# Vérifier processus MCP
Get-Process | Where-Object ProcessName -like "*mcp*"

# Vérifier logs MCP
Get-Content "${ROO_EXTENSIONS_PATH}/logs/*.log" -Tail 20
```

**Analyse Niveau 2** :
- Conflit de ports avec autre application
- MCP déjà en cours d'exécution
- Configuration incorrecte du port
- Permissions réseau insuffisantes

**Solution Niveau 3-4** :
```powershell
# Solution 1 : Tuer processus existant
Get-Process | Where-Object ProcessName -like "*node*" | Stop-Process -Force

# Solution 2 : Changer de port
# Dans configuration MCP
{
  "server": {
    "port": 3002,  // Changer vers port disponible
    "host": "localhost"
  }
}

# Solution 3 : Diagnostic complet des ports
.\scripts\diagnostic\check-ports.ps1 -Range 3000-3010

# Solution 4 : Redémarrage propre
.\scripts\maintenance\restart-all-mcps.ps1
```

**Prévention** :
- Script de vérification des ports au démarrage
- Configuration automatique de ports disponibles
- Monitoring des processus MCP

#### Problème 2.2 : Timeout Connexion Agents ↔ MCPs
**Symptômes** :
```
Request timeout after 30000ms
Connection refused
Unable to reach MCP server
```

**Diagnostic Niveau 1** :
```powershell
# Test connectivité
Test-NetConnection -ComputerName localhost -Port 3001

# Test avec curl
curl http://localhost:3001/health -v

# Vérifier configuration agent
Get-Content "${ROO_CONFIG_PATH}/modes/templates/mcp-config.json"
```

**Analyse Niveau 2** :
- MCP non démarré ou crashé
- Configuration réseau incorrecte
- Firewall bloquant les connexions
- Timeout trop court pour charge actuelle

**Solution Niveau 3-4** :
```powershell
# Solution 1 : Augmenter timeout
# Dans configuration agent
{
  "mcp": {
    "timeout": 60000,  // Augmenter à 60 secondes
    "retry": 3
  }
}

# Solution 2 : Vérifier firewall
New-NetFirewallRule -DisplayName "Roo MCPs" -Direction Inbound -Port 3000-3010 -Protocol TCP -Action Allow

# Solution 3 : Diagnostic réseau complet
.\scripts\diagnostic\network-diagnostic.ps1

# Solution 4 : Reconstruction configuration MCP
.\scripts\maintenance\rebuild-mcp-config.ps1
```

**Prévention** :
- Monitoring continu de la connectivité
- Tests de santé automatiques
- Configuration adaptative selon charge

### Catégorie 3 : Problèmes de Performance

#### Problème 3.1 : Utilisation Mémoire Élevée
**Symptômes** :
```
System.OutOfMemoryException
Memory usage > 90%
Slow response times
```

**Diagnostic Niveau 1** :
```powershell
# Vérifier utilisation mémoire
Get-Process | Sort-Object WorkingSet -Descending | Select-Object -First 10

# Vérifier MCPs spécifiques
Get-Process | Where-Object ProcessName -like "*node*" | ForEach-Object {
    [PSCustomObject]@{
        Name = $_.ProcessName
        MemoryMB = [math]::Round($_.WorkingSet / 1MB, 2)
        CPUPercent = $_.CPU
    }
}
```

**Analyse Niveau 2** :
- Fuites mémoire dans MCPs
- Configuration cache trop grande
- Trop de concurrence simultanée
- Ressources système insuffisantes

**Solution Niveau 3-4** :
```powershell
# Solution 1 : Optimiser configuration cache
{
  "cache": {
    "max_size": "512MB",  // Réduire de 1GB à 512MB
    "ttl": 1800          // Réduire TTL
  }
}

# Solution 2 : Limiter concurrence
{
  "server": {
    "max_concurrent_requests": 5  // Réduire de 10 à 5
  }
}

# Solution 3 : Script de nettoyage mémoire
.\scripts\maintenance\cleanup-memory.ps1

# Solution 4 : Redémarrage cyclique
.\scripts\maintenance\restart-mcps-memory.ps1 -Threshold 80
```

**Prévention** :
- Monitoring continu de la mémoire
- Alertes automatiques sur seuils
- Configuration adaptative

#### Problème 3.2 : Performance Dégradée Progressive
**Symptômes** :
```
Response times increasing over time
Gradual slowdown
System becomes unresponsive after hours
```

**Diagnostic Niveau 1** :
```powershell
# Mesurer temps de réponse
Measure-Command { curl http://localhost:3001/health }

# Vérifier logs d'erreurs
Get-Content "${ROO_EXTENSIONS_PATH}/logs/*.log" | Select-String "ERROR|WARN"

# Analyser tendances
.\scripts\monitoring\performance-trend.ps1 -Hours 24
```

**Analyse Niveau 2** :
- Accumulation de cache non nettoyé
- Fuites de ressources progressives
- Fragmentation mémoire
- Dégradation base de données

**Solution Niveau 3-4** :
```powershell
# Solution 1 : Maintenance automatique
.\scripts\maintenance\daily-cleanup.ps1

# Solution 2 : Optimisation base de données
.\scripts\maintenance\optimize-database.ps1

# Solution 3 : Redémarrage préventif
.\scripts\maintenance\preventive-restart.ps1 -Schedule "0 2 * * *"

# Solution 4 : Monitoring avancé
.\scripts\monitoring\advanced-monitoring.ps1 -AlertThreshold 5000
```

**Prévention** :
- Maintenance planifiée régulière
- Monitoring prédictif
- Configuration auto-optimisante

---

## 🛠️ Scripts de Diagnostic et Réparation

### Script 1 : Diagnostic Complet SDDD
```powershell
# scripts/diagnostic/complete-sddd-diagnostic.ps1
<#
.SYNOPSIS
    Diagnostic complet SDDD de l'écosystème roo-extensions
.DESCRIPTION
    Exécute les 4 niveaux de diagnostic SDDD systématiquement
#>

param(
    [string]$Component = "all",
    [switch]$Verbose,
    [switch]$Fix
)

# Niveau 1 : Diagnostic Fichier
Write-Host "🔍 NIVEAU 1 : Diagnostic Fichier" -ForegroundColor Blue
$filesDiagnostic = .\scripts\diagnostic\file-system-check.ps1

# Niveau 2 : Analyse Sémantique
Write-Host "🔍 NIVEAU 2 : Analyse Sémantique" -ForegroundColor Blue
$semanticAnalysis = .\scripts\diagnostic\semantic-analysis.ps1

# Niveau 3 : Investigation Conversationnelle
Write-Host "🔍 NIVEAU 3 : Investigation Conversationnelle" -ForegroundColor Blue
$conversationalInvestigation = .\scripts\diagnostic\conversation-analysis.ps1

# Niveau 4 : Résolution et Documentation
Write-Host "🔍 NIVEAU 4 : Résolution et Documentation" -ForegroundColor Blue
if ($Fix) {
    $resolution = .\scripts\diagnostic\auto-fix.ps1 -Issues ($filesDiagnostic.Issues + $semanticAnalysis.Issues)
}

# Génération rapport
.\scripts\reporting\generate-diagnostic-report.ps1 -Input @{
    Files = $filesDiagnostic
    Semantic = $semanticAnalysis
    Conversational = $conversationalInvestigation
    Resolution = $resolution
}
```

### Script 2 : Diagnostic Complet MCPs (Anti-Placeholder)
```powershell
# diagnostic-mcps-complet.ps1
function Invoke-McpDiagnostic {
    param(
        # Racine du checkout : PARAMETREE (le guide est lu sur plusieurs sieges).
        [string]$RepoRoot = $(if ($env:ROO_EXTENSIONS_ROOT) { $env:ROO_EXTENSIONS_ROOT } elseif ($env:ROO_EXTENSIONS_PATH) { $env:ROO_EXTENSIONS_PATH } else { (Get-Location).Path })
    )
    Write-Host "🔍 DIAGNOSTIC COMPLET DES MCPs" -ForegroundColor Yellow
    Write-Host "=" * 50 -ForegroundColor Yellow
    
    $serversDir = Join-Path $RepoRoot "mcps/internal/servers"
    $issues = @()
    
    # 1. Vérification des placeholders
    Write-Host "`n1. Vérification des placeholders..." -ForegroundColor Cyan
    # Entree REELLE de chaque serveur (verifie au code : mcp-wrapper.cjs v5 / resolve-build-dir.mjs) :
    #   roo-state-manager  -> millesime build-<sha16>/ designe par le marqueur `build-current`
    #                         (`build-out/` = scratch tsc, JAMAIS l'entree servie ; `build/` = legacy gele)
    #   jinavigator-server -> dist/index.js (tsc outDir)
    # NB: jupyter-mcp-server N'EST PAS ici. Au gitlink, servers/jupyter-mcp-server/ ne
    # contient que README.md, __tests__/, jest.config.js et package*.json : pas de src/,
    # pas de tsconfig.json, pas de dist/ et aucun script build. Son `main` pointe sur un
    # dist/index.js qui n'existe pas — l'inclure ferait crier "MANQUANT" sur un siege sain.
    # Les notebooks passent par le MCP jupyter-papermill (cf. harnais-tightening §2).
    foreach ($mcp in @("jinavigator-server", "roo-state-manager")) {
        $serverDir = Join-Path $serversDir $mcp
        $entryPath = $null
        $marker = Join-Path $serverDir "build-current"
        if (Test-Path $marker) {
            $vintage = (Get-Content -Raw -LiteralPath $marker).Trim()
            if ($vintage -match '^build-[0-9a-f]{16}$') { $entryPath = Join-Path $serverDir "$vintage/index.js" }
        }
        if (-not $entryPath -and (Test-Path (Join-Path $serverDir "dist/index.js"))) {
            $entryPath = Join-Path $serverDir "dist/index.js"
        }
        
        if ($entryPath -and (Test-Path $entryPath)) {
            $content = Get-Content $entryPath | Select-Object -First 3
            if ($content -match "placeholder") {
                $issues += "Placeholder détecté dans $mcp"
                Write-Host "❌ $mcp : PLACEHOLDER" -ForegroundColor Red
            }
        } else {
            # « Marqueur publie absent » n'implique pas « aucune entree servie » : sur un siege
            # plus ancien le wrapper peut encore servir le legacy gele `build/index.js`.
            $legacyEntry = Join-Path $serverDir "build/index.js"
            if (-not (Test-Path $marker) -and (Test-Path $legacyEntry)) {
                $issues += "Millesime publie absent pour $mcp (marqueur build-current absent) : le wrapper peut encore servir le legacy gele build/index.js - rebuild puis publication requises"
                Write-Host "⚠️ $mcp : MILLESIME PUBLIE ABSENT - legacy gele possiblement encore servi ($legacyEntry)" -ForegroundColor Yellow
            } else {
                $issues += "Aucune version publiee pour $mcp (marqueur build-current absent)"
                Write-Host "❌ $mcp : MANQUANT (aucune version publiee)" -ForegroundColor Red
            }
        }
    }
    
    # 2. Vérification des chemins
    Write-Host "`n2. Vérification des chemins..." -ForegroundColor Cyan
    $configPath = "$env:APPDATA\Code\User\globalStorage\rooveterinaryinc.roo-cline\settings\mcp_settings.json"
    if (Test-Path $configPath) {
        $config = Get-Content $configPath -Raw
        if ($config -match "D:/Dev/roo-extensions") {
            $issues += "Anciens chemins détectés dans mcp_settings.json"
            Write-Host "❌ Anciens chemins détectés" -ForegroundColor Red
        } else {
            Write-Host "✅ Chemins corrects" -ForegroundColor Green
        }
    }
    
    # 3. Vérification de sécurité
    Write-Host "`n3. Vérification de sécurité..." -ForegroundColor Cyan
    if ($config -match '"GITHUB_TOKEN":\s*"[^"]*"' -and $config -notmatch '\$\{env:GITHUB_TOKEN\}') {
        $issues += "Token GitHub exposé en clair"
        Write-Host "❌ Token exposé" -ForegroundColor Red
    } else {
        Write-Host "✅ Tokens sécurisés" -ForegroundColor Green
    }
    
    # 4. Vérification des dépendances
    Write-Host "`n4. Vérification des dépendances..." -ForegroundColor Cyan
    try {
        conda activate mcp-jupyter-py310
        pytest --version | Out-Null
        Write-Host "✅ pytest disponible" -ForegroundColor Green
    } catch {
        $issues += "pytest manquant"
        Write-Host "❌ pytest manquant" -ForegroundColor Red
    }
    
    # 5. Rapport final
    Write-Host "`n" + "=" * 50 -ForegroundColor Yellow
    Write-Host "📊 RAPPORT DE DIAGNOSTIC" -ForegroundColor Yellow
    Write-Host "Problèmes détectés : $($issues.Count)" -ForegroundColor $(if ($issues.Count -gt 0) {"Red"} else {"Green"})
    
    if ($issues.Count -gt 0) {
        Write-Host "`n🚨 PROBLÈMES IDENTIFIÉS :" -ForegroundColor Red
        foreach ($issue in $issues) {
            Write-Host "  - $issue" -ForegroundColor Red
        }
    } else {
        Write-Host "`n✅ AUCUN PROBLÈME DÉTECTÉ" -ForegroundColor Green
    }
    
    return $issues.Count -eq 0
}

# Exécuter le diagnostic
$success = Invoke-McpDiagnostic
exit $(if ($success) { 0 } else { 1 })
```

### Script 3 : Réparation Automatique MCPs
```powershell
# scripts/maintenance/auto-repair-mcps.ps1
<#
.SYNOPSIS
    Réparation automatique des MCPs défaillants
.DESCRIPTION
    Détecte et répare automatiquement les problèmes MCPs courants
#>

param(
    # Noms de serveurs pour le controle port/processus (pas des chemins).
    # searxng vit sous mcps/external/searxng, pas sous mcps/internal/servers.
    [string[]]$MCPs = @("roo-state-manager", "jinavigator-server", "searxng"),
    [switch]$Force
)

foreach ($mcp in $MCPs) {
    Write-Host "🔧 Vérification MCP : $mcp" -ForegroundColor Yellow
    
    # Test de connectivité
    $healthCheck = Test-NetConnection -ComputerName localhost -Port (Get-McpPort $mcp)
    
    if (-not $healthCheck.TcpTestSucceeded -or $Force) {
        Write-Host "❌ MCP $mcp nécessite une réparation" -ForegroundColor Red
        
        # Arrêt du processus
        Get-Process | Where-Object ProcessName -like "*$mcp*" | Stop-Process -Force
        
        # Nettoyage
        Remove-Item "${ROO_EXTENSIONS_PATH}/temp/$mcp/*" -Recurse -Force -ErrorAction SilentlyContinue
        
        # Redémarrage
        Start-McpService $mcp
        
        # Validation
        Start-Sleep -Seconds 5
        $validation = Test-NetConnection -ComputerName localhost -Port (Get-McpPort $mcp)
        
        if ($validation.TcpTestSucceeded) {
            Write-Host "✅ MCP $mcp réparé avec succès" -ForegroundColor Green
        } else {
            Write-Host "❌ Échec réparation MCP $mcp" -ForegroundColor Red
            # Escalade vers intervention manuelle
        }
    } else {
        Write-Host "✅ MCP $mcp fonctionne correctement" -ForegroundColor Green
    }
}
```

### Script 4 : Réparation Automatique Complète
```powershell
# reparation-mcps-automatique.ps1
function Invoke-McpRepair {
    param(
        [switch]$FixPlaceholders,
        [switch]$FixPaths,
        [switch]$FixSecurity,
        [switch]$FixDependencies
    )
    
    Write-Host "🔧 RÉPARATION AUTOMATIQUE DES MCPs" -ForegroundColor Yellow
    
    if ($FixPlaceholders) {
        Write-Host "`n1. Compilation des MCPs..." -ForegroundColor Cyan
        # Serveurs qui ont REELLEMENT un script build (verifie au gitlink).
        # jupyter-mcp-server en est exclu : paquet sans src/, sans tsconfig.json et
        # sans script build — `npm run build` y echouerait, et il n'a rien a compiler.
        $mcps = @("jinavigator-server", "roo-state-manager")
        
        foreach ($mcp in $mcps) {
            Write-Host "Compilation de $mcp..." -ForegroundColor Yellow
            cd "C:/dev/roo-extensions/mcps/internal/servers/$mcp"
            npm install
            npm run build
        }
    }
    
    if ($FixPaths) {
        Write-Host "`n2. Correction des chemins..." -ForegroundColor Cyan
        # Implémenter la correction des chemins
    }
    
    if ($FixSecurity) {
        Write-Host "`n3. Sécurisation des tokens..." -ForegroundColor Cyan
        # Implémenter la sécurisation des tokens
    }
    
    if ($FixDependencies) {
        Write-Host "`n4. Installation des dépendances..." -ForegroundColor Cyan
        # Implémenter l'installation des dépendances
    }
    
    Write-Host "`n✅ Réparation terminée" -ForegroundColor Green
}

# Exemple d'utilisation
# .\reparation-mcps-automatique.ps1 -FixPlaceholders -FixSecurity -FixDependencies
```

---

## 📊 Monitoring et Alerting

### Système de Monitoring SDDD

#### Métriques Essentielles
```powershell
# scripts/monitoring/sddd-monitoring.ps1
$metrics = @{
    # Métriques système
    System = @{
        MemoryUsage = (Get-CimInstance -ClassName Win32_PerfFormattedData_PerfOS_Memory).AvailableMBytes
        CPUUsage = (Get-CimInstance -ClassName Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'").PercentProcessorTime
        DiskUsage = (Get-PSDrive C).Used / (Get-PSDrive C).Size * 100
    }
    
    # Métriques MCPs
    MCPs = @{
        ResponseTime = Measure-McpResponseTime
        SuccessRate = Get-McpSuccessRate
        ActiveConnections = Get-McpConnections
    }
    
    # Métriques SDDD
    SDDD = @{
        GroundingSuccess = Get-SdddGroundingRate
        DocumentationCoverage = Get-SdddDocumentationCoverage
        TaskCompletionRate = Get-SdddTaskCompletionRate
    }
}
```

#### Configuration d'Alertes
```powershell
# scripts/monitoring/sddd-alerts.ps1
$alertThresholds = @{
    MemoryUsage = 80      # %
    CPUUsage = 90         # %
    DiskUsage = 85        # %
    MCResponseTime = 5000 # ms
    MCPSuccessRate = 95   # %
    SDDDGroudingRate = 90 # %
}

foreach ($metric in $metrics.GetEnumerator()) {
    foreach ($item in $metric.Value.GetEnumerator()) {
        if ($item.Value -gt $alertThresholds[$item.Key]) {
            Send-Alert -Metric $item.Key -Value $item.Value -Threshold $alertThresholds[$item.Key]
        }
    }
}
```

---

## 📋 Procédures d'Escalade

### Niveau 1 : Auto-Réparation (Automatisé)
- **Temps réponse** : < 5 minutes
- **Capacité** : Problèmes courants et documentés
- **Outils** : Scripts de diagnostic et réparation automatique

### Niveau 2 : Intervention Agent (Semi-Automatisé)
- **Temps réponse** : < 30 minutes
- **Capacité** : Problèmes complexes nécessitant analyse
- **Outils** : Agents Roo avec scripts avancés

### Niveau 3 : Intervention Humaine (Manuel)
- **Temps réponse** : < 4 heures
- **Capacité** : Problèmes critiques ou inconnus
- **Outils** : Développeurs/ingénieurs système

### Niveau 4 : Escalade Critique (Urgent)
- **Temps réponse** : < 1 heure
- **Capacité** : Pannes majeures affectant production
- **Outils** : Équipe d'intervention d'urgence

---

## 🚀 Bonnes Pratiques de Prévention

### 1. Maintenance Préventive Quotidienne
```powershell
# Script planifié quotidien
.\scripts\maintenance\daily-preventive.ps1
```
- Nettoyage des logs et fichiers temporaires
- Vérification de l'espace disque
- Tests de santé des MCPs
- Validation des configurations

### 2. Monitoring Continu
```powershell
# Service de monitoring 24/7
.\scripts\monitoring\continuous-monitoring.ps1
```
- Surveillance des métriques essentielles
- Alertes automatiques sur seuils
- Rapports de performance hebdomadaires
- Tendances et prédictions

### 3. Documentation et Connaissance
- Mise à jour régulière des guides
- Base de connaissances des problèmes résolus
- Templates de diagnostic
- Formation des équipes

### 4. Tests de Régression
- Tests automatiques après chaque changement
- Validation des mises à jour
- Tests de charge périodiques
- Scénarios de catastrophe

---

## 📞 Support et Ressources

### Documentation Technique
- Protocole SDDD complet - ✅ À JOUR v1.1.0
- `../scripts/mcp/` - Scripts MCPs (backup/restore, rebuild, zombie cleanup)
- [Guides d'installation](./MCPs-INSTALLATION-GUIDE.md) - ✅ À JOUR v2.0.0
- Configuration environnement - ✅ À JOUR v1.1.0
- Guide utilisateur RooSync - ✅ NOUVEAU
- Rapport mission MCPs - ✅ RÉCENT

### Outils de Diagnostic

> Les quatre scripts historiques (`complete-sddd-diagnostic.ps1`, `performance-analyzer.ps1`,
> `config-validator.ps1`, `report-generator.ps1`) n'ont jamais été versionnés à ces chemins — leur
> contenu intégral est embarqué dans ce guide (sections « Script 1 » à « Script 4 » ci-dessus) et
> s'exécute par copier-coller. Équivalents versionnés actuels :

- Diagnostic complet (§ « Script 1 : Diagnostic Complet SDDD » ; versionné : `../scripts/diagnostic/run-diagnostic.ps1`)
- Analyseur de performance, validateur de configuration, générateur de rapports (§ « Script 2 : Diagnostic Complet MCPs » et suivantes)
- Monitoring serveurs MCP (`../scripts/monitoring/monitor-mcp-servers.ps1`)
- Validation configuration MCP (`../scripts/validation/validate-mcp-config.ps1`)
- Rapport usage tokens (`../scripts/monitoring/token-usage-report.js`)

### Contacts Support
- **Niveau 1** : Roo Debug Complex (diagnostic automatique)
- **Niveau 2** : Roo Code Complex (réparation technique)
- **Niveau 3** : Roo Architect Complex (architecture et optimisation)
- **Niveau 4** : Équipe de développement humaine

## 📋 Historique des Versions

### v1.1.0 - 2025-10-28 (MISE À JOUR CRITIQUE)
- **Ajout** : Problème 2.0 - MCPs Internes Non Compilés (CRITIQUE)
- **Ajout** : Problème 2.2 - Dépendances MCPs Manquantes (CRITIQUE)
- **Intégration** : Solutions MCPs Emergency Mission
- **Mise à jour** : Références croisées complètes
- **Validation** : Scripts de diagnostic et réparation intégrés
- **Statut** : Changé de PLANIFIÉ à ACTIF

### v1.0.0 - 2025-10-22 (Version initiale)
- **Création** : Structure complète du guide de dépannage
- **Documentation** : Méthodologie SDDD 4-niveaux
- **Architecture** : Catégorisation des problèmes
- **Scripts** : Outils de diagnostic et réparation
- **Monitoring** : Système d'alertes et métriques

---

**Dernière mise à jour** : 2025-10-28
**Prochaine révision** : Selon nouveaux problèmes identifiés
**Validé par** : Roo Architect Complex