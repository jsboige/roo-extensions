# Point d'entrée des suites Pester du dashboard-listener (#5907).
#
# Ces sept suites vivaient dans tests/Pester et AUCUN job CI ne les exécutait.
# Trois d'entre elles étaient ROUGES sur main — 21 échecs sous pwsh, 31 sous
# Windows PowerShell 5.1 — et rien ne le voyait. Elles sont Windows-only
# ($env:TEMP, chemins Windows), donc elles tournent sur le runner windows-latest,
# sur les DEUX moteurs : la flotte lance le listener avec powershell.exe 5.1, et
# c'est sous 5.1 que dix des treize échecs de dashboard-listener.tests.ps1
# vivaient (le paramètre -Encoding UTF8NoBOM n'existe pas sous 5.1).
#
# Le script appelle le runner commun (scripts/testing/run-pester-tests.ps1) une
# suite par appel : le nom du fichier de résultat NUnit est dérivé du chemin
# passé, et une liste de chemins longue produit un nom plus long que MAX_PATH
# sous Windows (#5907, mesuré : « La syntaxe du nom de fichier ... est
# incorrecte »).
#
# Utilisation :
#   pwsh -File scripts/testing/run-listener-pester-suites.ps1
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/testing/run-listener-pester-suites.ps1

[CmdletBinding()]
param(
    # Racine du dépôt (par défaut : deux niveaux au-dessus de ce script).
    #
    # Le nom n'est PAS $RepoRoot : dashboard-listener.tests.ps1 fait
    # "Remove-Variable ... RepoRoot -Scope Global" dans son AfterAll, et les
    # variables d'un script de premier niveau SONT globales — la variable
    # disparaissait donc au milieu de la boucle (mesuré : « Nous ne pouvons pas
    # lier l'argument au paramètre "Path", car il s'agit d'une valeur nulle »).
    [Parameter(Mandatory = $false)]
    [string]$RepoRootPath = ''
)

$ErrorActionPreference = 'Stop'

# $PSScriptRoot n'est PAS disponible dans la valeur par défaut d'un paramètre
# sous Windows PowerShell 5.1 (mesuré : « Impossible de lier l'argument au
# paramètre "Path", car il s'agit d'une chaîne vide ») — la racine est donc
# calculée ici, pas dans le param().
if (-not $RepoRootPath) {
    $RepoRootPath = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
}

$suites = @(
    'tests/Pester/dashboard-listener.Get-WorkspacePathMaps.tests.ps1',
    'tests/Pester/dashboard-listener.integration.tests.ps1',
    'tests/Pester/dashboard-listener.tests.ps1',
    'tests/Pester/dashboard-listener.Get-WakeTargetMachine.tests.ps1',
    'tests/Pester/dashboard-listener.Resolve-WorkspacePath.Tests.ps1',
    'tests/Pester/dashboard-listener.WakeBot.Tests.ps1',
    'tests/Pester/dashboard-listener.WakeTarget.Tests.ps1'
)

$runner = Join-Path $RepoRootPath 'scripts/testing/run-pester-tests.ps1'
if (-not (Test-Path $runner)) {
    Write-Error "Pester runner not found: $runner"
    exit 1
}

Push-Location $RepoRootPath
try {
    foreach ($suite in $suites) {
        $path = Join-Path $RepoRootPath $suite
        if (-not (Test-Path $path)) {
            Write-Error "Suite not found: $path"
            exit 1
        }
        Write-Host "=== [$suite] (count=$($suites.Count)) ($($PSVersionTable.PSEdition) $($PSVersionTable.PSVersion))"
        # & (pas point-sourcing) : le `exit` du runner arrête le runner, pas ce
        # script — le code de sortie est lu ici et redonné au job CI.
        #
        # $LASTEXITCODE est remis à $null AVANT l'appel : un script appelé qui
        # se termine NORMALEMENT ne le touche pas (il resterait le code d'une
        # commande native précédente — mesuré : 1 ici malgré 24/24 verts), alors
        # qu'un `exit N` du runner y pose N. La suite est donc verte quand la
        # variable est restée à $null (ou 0) après l'appel.
        $global:LASTEXITCODE = $null
        & $runner -Path $suite -CI
        $code = $LASTEXITCODE
        if ($null -ne $code -and $code -ne 0) {
            Write-Error "Suite FAILED: $suite (exit $code)"
            exit $code
        }
    }
}
finally {
    Pop-Location
}

Write-Host "All $($suites.Count) dashboard-listener suites passed ($($PSVersionTable.PSEdition) $($PSVersionTable.PSVersion))."
exit 0
