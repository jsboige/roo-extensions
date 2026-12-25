<#
.SYNOPSIS
    Reports the PowerShell scripts where an inline Invoke-Pester call contaminates
    the short variables $p / $d of the calling scope (#5723).
.DESCRIPTION
    CLI wrapper over scripts/common/pester-scope-guards.ps1.

    A launcher that calls Invoke-Pester inline and keeps a short variable
    ($p = output path) silently redirects its own output: Pester's
    Invoke-InNewScriptScope writes $p = <Pester module dir>/Pester.ScriptScope.ps1
    into the caller's scope. Measured 23/12/2026 on myia-po-2026 (#5723) — an
    Out-File -FilePath $p overwrote an installed Pester module file.

    Usage:
      powershell -ExecutionPolicy Bypass -File scripts\diagnostic\check-pester-inline-scope.ps1
      powershell -ExecutionPolicy Bypass -File scripts\diagnostic\check-pester-inline-scope.ps1 -Path <file.ps1>

    Exit code: 0 = no finding, 1 = at least one finding, 2 = nothing was
    analysed (a path that does not exist, or no .ps1 / .psm1 under it).
.NOTES
    Issue #5723. Scanner: scripts/common/pester-scope-guards.ps1.
#>
param(
    # Fichiers ou dossiers a scanner (defaut : la racine du depot).
    [Parameter(Mandatory = $false)]
    [string[]]$Path,

    # Signaler aussi les fichiers dont l'AST n'a pas pu etre lu.
    [Parameter(Mandatory = $false)]
    [switch]$IncludeUnparsable
)

$ErrorActionPreference = 'Stop'

$repoRoot = (Resolve-Path -LiteralPath (Join-Path (Join-Path $PSScriptRoot '..') '..')).Path
$guardFile = Join-Path (Join-Path (Join-Path $repoRoot 'scripts') 'common') 'pester-scope-guards.ps1'
. $guardFile

$scanPaths = if ($Path) { $Path } else { $repoRoot }

$fileCount = 0
foreach ($entry in $scanPaths) {
    if (-not (Test-Path -LiteralPath $entry)) {
        Write-Host "NON MESURE - chemin introuvable : $entry"
        exit 2
    }
    $fileCount += @(Get-PesterGuardCandidateFile -Root $entry).Count
}
if ($fileCount -eq 0) {
    Write-Host "NON MESURE - aucun fichier .ps1 / .psm1 dans : $($scanPaths -join ', ')"
    exit 2
}

$findings = @(Get-PesterInlineScopeFinding -Path $scanPaths -IncludeUnparsable:$IncludeUnparsable)

if ($findings.Count -eq 0) {
    Write-Host "OK - $fileCount fichier(s) : aucun appel inline a Invoke-Pester contamine `$p / `$d dans : $($scanPaths -join ', ')"
    exit 0
}

foreach ($finding in $findings) {
    if ($finding.Unparsable) {
        Write-Warning "$($finding.File):$($finding.Line) - $($finding.Snippet)"
        continue
    }
    Write-Host ('VIOLATION {0}:{1} - Invoke-Pester inline contamine ${2} lue ligne {3} (portee {4})' -f `
            $finding.File, $finding.Line, $finding.Variable, $finding.VariableLine, $finding.Scope)
}

Write-Host ("{0} constat(s) - corriger : lancer Pester dans un processus separe (pwsh -NoProfile -File) ou renommer les variables courtes." -f $findings.Count)
exit 1
