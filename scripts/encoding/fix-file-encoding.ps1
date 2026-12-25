<#
.SYNOPSIS
    Corrige les problèmes d'encodage (mojibake) dans le contenu des fichiers texte.

.DESCRIPTION
    Ce script lit le contenu de fichiers spécifiés, recherche des séquences de caractères
    connues résultant d'un double ou triple encodage (ex: Ã© pour é), et les remplace
    par les caractères corrects. Il est particulièrement utile pour réparer des fichiers
    JSON ou de configuration corrompus.

.PARAMETER Path
    Spécifie le chemin d'un ou plusieurs fichiers ou répertoires à traiter.

.PARAMETER Include
    Filtre les fichiers à traiter en fonction d'un modèle (ex: "*.json", "*.md"). Par défaut, tous les fichiers sont considérés.

.PARAMETER Recurse
    Indique au script de traiter les fichiers dans les sous-répertoires de manière récursive.

.PARAMETER WhatIf
    Simule l'exécution du script. Affiche les fichiers qui seraient modifiés sans
    appliquer réellement les changements.

.PARAMETER Force
    Force l'écrasement des fichiers de sauvegarde s'ils existent déjà.

.EXAMPLE
    .\fix-file-encoding.ps1 -Path ".\roo-modes\configs\standard-modes.json"
    Description: Corrige un seul fichier.

.EXAMPLE
    .\fix-file-encoding.ps1 -Path ".\docs\" -Include "*.md" -Recurse
    Description: Corrige tous les fichiers Markdown dans le répertoire 'docs' et ses sous-répertoires.

.EXAMPLE
    .\fix-file-encoding.ps1 -Path ".\roo-modes\configs\" -WhatIf
    Description: Montre quels fichiers seraient modifiés dans le répertoire de configurations sans les changer.

.NOTES
    Auteur: Roo (IA)
    Date: 20/08/2025
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true, Position=0, ValueFromPipeline=$true)]
    [string[]]$Path,

    [Parameter(Mandatory=$false)]
    [string[]]$Include = "*",

    [Parameter(Mandatory=$false)]
    [switch]$Recurse,

    [Parameter(Mandatory=$false)]
    [switch]$WhatIf,

    [Parameter(Mandatory=$false)]
    [switch]$Force
)

begin {
    # La table est calculée, pas écrite : une séquence mojibake littérale contient
    # des guillemets typographiques (cp1252 0x84, 0x93, 0x94) que PowerShell lit
    # comme des délimiteurs de chaîne. Pour chaque caractère attendu, on produit
    # ses formes simple (UTF-8 relu en cp1252) et double.
    $targets = @(
        'é', 'è', 'ê', 'à', 'ç', 'î', 'ï', 'ô', 'ù', 'û', 'â', 'ë', 'ä', 'ö', 'ü', 'ñ',
        'É', 'È', 'Ê', 'À', 'Ç', 'Î', 'Ï', 'Ô', 'Ù', 'Û', 'Â',
        '💻', '🪲', '🏗️', '❓', '🪃', '👨‍💼', '€'
    )
    $cp1252 = [System.Text.Encoding]::GetEncoding(1252)
    $utf8 = [System.Text.UTF8Encoding]::new($false)
    # Ordinal : des séquences peuvent ne différer que par la casse (Š et š).
    $replacements = [System.Collections.Generic.Dictionary[string, string]]::new([System.StringComparer]::Ordinal)
    $pairs = @($targets | ForEach-Object { , @($_, $_) })
    # L'apostrophe typographique (U+2019) revient en apostrophe ASCII.
    $pairs += , @([string][char]0x2019, "'")
    foreach ($pair in $pairs) {
        $once = $cp1252.GetString($utf8.GetBytes($pair[0]))
        $twice = $cp1252.GetString($utf8.GetBytes($once))
        $replacements[$once] = $pair[1]
        $replacements[$twice] = $pair[1]
    }
    # Les séquences les plus longues d'abord.
    $orderedKeys = @($replacements.Keys | Sort-Object -Property Length -Descending)

    function Write-ColorOutput($Message, $Color) {
        Write-Host $Message -ForegroundColor $Color
    }
}

process {
    foreach ($p in $Path) {
        if (-not (Test-Path $p)) {
            Write-ColorOutput "Chemin introuvable: $p" "Red"
            continue
        }

        $files = Get-ChildItem -Path $p -Include $Include -Recurse:$Recurse -File

        foreach ($file in $files) {
            Write-ColorOutput "--- Traitement de $($file.FullName) ---" "Cyan"

            $backupPath = "$($file.FullName).bak"
            if ((Test-Path $backupPath) -and !$Force) {
                Write-ColorOutput "Sauvegarde existante trouvée. Utilisez -Force pour écraser." "Yellow"
                continue
            } else {
                if ($WhatIf) {
                    Write-ColorOutput "[WhatIf] Sauvegarde serait créée: $backupPath" "Magenta"
                } else {
                    Copy-Item -Path $file.FullName -Destination $backupPath -Force
                    Write-ColorOutput "Sauvegarde créée: $backupPath" "Green"
                }
            }

            # UTF-8 strict : lu en ANSI (défaut de PowerShell 5.1), tout caractère
            # absent de la table serait réécrit en mojibake.
            try {
                $originalContent = [System.IO.File]::ReadAllText($file.FullName, [System.Text.UTF8Encoding]::new($false, $true))
            } catch {
                Write-ColorOutput "Fichier non UTF-8, laissé tel quel." "Yellow"
                continue
            }
            $correctedContent = $originalContent

            foreach ($key in $orderedKeys) {
                $correctedContent = $correctedContent.Replace($key, $replacements[$key])
            }
            
            # Une deuxième passe peut corriger des encodages multiples
            foreach ($key in $orderedKeys) {
                $correctedContent = $correctedContent.Replace($key, $replacements[$key])
            }

            if ($originalContent -eq $correctedContent) {
                Write-ColorOutput "Aucun problème d'encodage détecté. Fichier inchangé." "Gray"
                continue
            }

            Write-ColorOutput "Problèmes d'encodage détectés. Correction appliquée." "Yellow"

            if ($WhatIf) {
                Write-ColorOutput "[WhatIf] Le fichier serait modifié." "Magenta"
            } else {
                try {
                    [System.IO.File]::WriteAllText($file.FullName, $correctedContent, ([System.Text.UTF8Encoding]::new($false)))
                    Write-ColorOutput "Fichier corrigé et sauvegardé en UTF-8 (sans BOM)." "Green"

                    if ($file.Extension -eq ".json") {
                        $jsonContent = Get-Content -Path $file.FullName -Raw
                        $jsonContent | ConvertFrom-Json -ErrorAction Stop | Out-Null
                        Write-ColorOutput "Validation JSON réussie." "Green"
                    }
                } catch {
                    Write-ColorOutput "ERREUR lors de la correction ou de la validation JSON." "Red"
                    Write-ColorOutput $_.Exception.Message "Red"
                    Write-ColorOutput "Restauration du fichier à partir de la sauvegarde..." "Yellow"
                    Copy-Item -Path $backupPath -Destination $file.FullName -Force
                }
            }
        }
    }
}