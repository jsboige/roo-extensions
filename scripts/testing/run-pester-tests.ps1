# Point d'entrée pour l'exécution des tests Pester
#
# Exécuté en CI par le job `unit-pester` (.github/workflows/ci.yml, #3216) :
#   pwsh -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit -CI
# Toute invocation fait sortir le process avec un exit code = nombre d'échecs
# (non-nul → appelant rouge). `-CI` reste accepté pour compatibilité des appelants,
# mais omettre ce switch ne doit jamais transformer une suite rouge en succès.

param (
    [Parameter(Mandatory=$false)]
    [string[]]$Path = @('scripts/testing'),

    [Parameter(Mandatory=$false)]
    [switch]$CI,

    # #5661 : dossier du résultat NUnit que lit le recensement de fin de CI
    # (scripts/testing/census-pester-skipped.ps1). Défaut : outputs/ci/pester du
    # dépôt (outputs/ est ignoré par git, un run local laisse l'arbre propre).
    [Parameter(Mandatory=$false)]
    [string]$ResultsDir
)

try {
    # Détection et installation de Pester si nécessaire (les runners ubuntu
    # n'ont pas Pester préinstallé, contrairement aux runners Windows)
    if (-not (Get-Module -ListAvailable -Name Pester)) {
        Write-Host "Pester n'est pas installé. Tentative d'installation..."
        Install-Module -Name Pester -Force -SkipPublisherCheck -Scope CurrentUser
    }

    # Importation du module Pester
    Import-Module Pester -Force

    # #5661 : chaque invocation écrit un résultat NUnit que le recensement de fin
    # de CI relit (tests sautés partout). Sans fichier, une invocation ne laisse
    # aucune trace de ses tests sautés ; un job dont le dossier d'artefacts est vide
    # est refusé par le recensement. Un fichier par invocation : le premier segment
    # nomme le -Path (le recensement retrouve le fichier de chaque test dedans).
    if (-not $ResultsDir) {
        $ResultsDir = Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) 'outputs/ci/pester'
    }
    New-Item -ItemType Directory -Path $ResultsDir -Force | Out-Null
    $slug = (@($Path | ForEach-Object { $_ -replace '[\\/:*?"<>|\s]+', '_' }) -join '+')
    $resultPath = Join-Path $ResultsDir ('{0}-{1}-{2}.xml' -f $slug, $PID, (Get-Date).ToString('yyyyMMdd-HHmmss-fff'))

    # Configuration de Pester en tant que Hashtable.
    # Run.Exit (et pas un hypothétique Run.CI, qui n'existe pas et serait ignoré
    # silencieusement) : toute invocation doit propager les échecs au process.
    # Le switch -CI reste dans l'interface pour les appelants historiques.
    $pesterConfig = @{
        Run = @{
            Path = $Path
            Exit = $true
        }
        Output = @{
            Verbosity = 'Detailed'
        }
        TestResult = @{
            Enabled = $true
            OutputFormat = 'NUnitXml'
            OutputPath = $resultPath
            TestSuiteName = $slug
        }
    }

    # Exécution des tests — -Configuration propage le mode CI (exit code)
    Invoke-Pester -Configuration $pesterConfig
}
catch {
    Write-Error "Une erreur est survenue lors de l'exécution des tests : $_"
    exit 1
}
