# Tests unitaires du garde « Invoke-Pester inline contamine $p / $d » (#5723)
# Module : scripts/common/pester-scope-guards.ps1
# CLI : scripts/diagnostic/check-pester-inline-scope.ps1
#
# Mécanisme (Pester 6.x, Pester.psm1, Invoke-InNewScriptScope) : le wrapper
# `param ($private:p, $private:d)` est lié à l'état de session de l'APPELANT ;
# chaque appel inline à Invoke-Pester écrit donc dans la portée de l'appelant
#   $p = <dossier du module Pester>/Pester.ScriptScope.ps1
#   $d = la table de données @{ ScriptBlock = ... }
# Mesuré le 23/12/2026 sur myia-po-2026 (incident : Out-File -FilePath $p a écrasé
# un fichier du module Pester installé) et reproduit sur myia-ai-01 sous
# pwsh 7.6.11 / Pester 6.1.0 et powershell.exe 5.1 / Pester 6.2.0.
#
# Pester 6.3.0 corrige la fuite (mesuré le 24/12/2026 sur myia-ai-01 : sous
# 6.1.0, 6.2.0 et 6.3.0 successivement, la fuite existe jusqu'à 6.2.0 inclus et
# 6.3.0 laisse $p et $d intacts, sous pwsh 7.6.11 comme sous powershell.exe 5.1).
# Le test de mécanisme suit donc la version mesurée sur l'hôte : la CI (ubuntu)
# installe Pester sans version épinglée, donc la dernière. Le garde, lui, reste
# inconditionnel — les sièges de la flotte ont encore 6.1.0 et 6.2.0 installés.
#
# Le garde est fondé sur l'AST, pas sur le texte : un `$p` dans un here-string de
# fixture (gh-as.Tests.ps1) ou dans un commentaire n'est pas une variable ; un `$p`
# lu dans une autre portée n'est pas contaminé. Un grep texte se trompe sur les deux.
#
# Syntaxe Pester v5 — exécuté en CI par le job `unit-pester` (#3216) via
# scripts/testing/run-pester-tests.ps1. Fonctionne sur pwsh Windows ET Linux.
#
# Usage:
#   pwsh -NoProfile -Command "Invoke-Pester -Path ./scripts/testing/unit/pester-inline-scope-guard.Tests.ps1 -Output Detailed"

$projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path

# Discovery-time copy: -Skip: conditions are evaluated during Pester's discovery
# pass, before BeforeAll executes (same gotcha as path-guards.Tests.ps1).
$script:HostExe = if (Get-Command pwsh -ErrorAction SilentlyContinue) { 'pwsh' } elseif (Get-Command powershell.exe -ErrorAction SilentlyContinue) { 'powershell.exe' } else { $null }

BeforeAll {
    $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
    . (Join-Path $projectRoot 'scripts/common/pester-scope-guards.ps1')
    # Run-phase copy: the discovery-time value above does not survive into the
    # scope the It blocks execute in.
    $script:HostExe = if (Get-Command pwsh -ErrorAction SilentlyContinue) { 'pwsh' } elseif (Get-Command powershell.exe -ErrorAction SilentlyContinue) { 'powershell.exe' } else { $null }

    $script:TempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ('pester-scope-guard-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $script:TempRoot -Force | Out-Null

    # Le parseur AST lit le fichier brut : fixtures en UTF-8 sans BOM.
    function Write-GuardFixture([string]$Name, [string]$Text) {
        $full = Join-Path $script:TempRoot $Name
        $directory = Split-Path -Parent $full
        if (-not (Test-Path -LiteralPath $directory)) { New-Item -ItemType Directory -Path $directory -Force | Out-Null }
        [System.IO.File]::WriteAllText($full, $Text, [System.Text.UTF8Encoding]::new($false))
        return $full
    }
}

AfterAll {
    Remove-Item -LiteralPath $script:TempRoot -Recurse -Force -ErrorAction SilentlyContinue
}

Describe "Garde Invoke-Pester inline - #5723" {

    Context "Détecte un lanceur fautif" {

        It "signale `$p lu après un appel inline dans la portée du script" {
            $file = Write-GuardFixture 'bad-script-scope.ps1' @'
$p = 'my-output.txt'
Invoke-Pester -Path .\t.Tests.ps1 -Output None
Out-File -FilePath $p -InputObject 'x'
'@
            $findings = @(Get-PesterInlineScopeFinding -Path $file)

            $findings.Count | Should -Be 1
            $findings[0].File | Should -Be 'bad-script-scope.ps1'
            $findings[0].Variable | Should -Be 'p'
            $findings[0].Line | Should -Be 2
            $findings[0].VariableLine | Should -Be 3
            $findings[0].Scope | Should -Be '<script>'
            $findings[0].Unparsable | Should -Be $false
        }

        It "signale `$d lu après l'appel dans une fonction, sans être neutralisé par le paramètre" {
            $file = Write-GuardFixture 'bad-function-scope.ps1' @'
function Invoke-Suite([string]$d) {
    Invoke-Pester -Path $d -Output None
    Write-Output "suite=$d"
}
'@
            $findings = @(Get-PesterInlineScopeFinding -Path $file)

            $findings.Count | Should -Be 1
            $findings[0].Variable | Should -Be 'd'
            $findings[0].Scope | Should -Be 'Invoke-Suite'
            $findings[0].VariableLine | Should -Be 3
        }

        It "signale une lecture de `$p jamais assigné dans la portée (le `$null attendu devient un chemin)" {
            $file = Write-GuardFixture 'bad-never-assigned.ps1' @'
Invoke-Pester -Path .\t.Tests.ps1 -Output None
if ($p) { Write-Host "unexpected: $p" }
'@
            $findings = @(Get-PesterInlineScopeFinding -Path $file)

            $findings.Count | Should -Be 1
            $findings[0].Variable | Should -Be 'p'
            $findings[0].VariableLine | Should -Be 2
        }

        It "un dossier est parcouru récursivement et le chemin est rendu relatif à la racine" {
            $null = Write-GuardFixture 'sub/dir/bad.ps1' @'
$p = 'x'
Invoke-Pester -Path .\t.Tests.ps1 -Output None
Out-File -FilePath $p
'@
            $findings = @(Get-PesterInlineScopeFinding -Path $script:TempRoot)

            @($findings | Where-Object { $_.File -eq 'sub/dir/bad.ps1' }).Count | Should -Be 1
        }

        It "signale <Name>" -ForEach @(
            @{ Name = 'un appel qualifié par le module'; Call = 'Pester\Invoke-Pester -Path .\t.Tests.ps1'; After = 'Out-File -FilePath $p' }
            @{ Name = 'une lecture de $script:p'; Call = 'Invoke-Pester -Path .\t.Tests.ps1'; After = 'Out-File -FilePath $script:p' }
            @{ Name = 'une lecture de $global:p'; Call = 'Invoke-Pester -Path .\t.Tests.ps1'; After = 'Out-File -FilePath $global:p' }
            @{ Name = 'une affectation composée'; Call = 'Invoke-Pester -Path .\t.Tests.ps1'; After = '$p += ".bak"' }
            @{ Name = 'une affectation sous un if'; Call = 'Invoke-Pester -Path .\t.Tests.ps1'; After = 'if ($Keep) { $p = "a" }; Out-File -FilePath $p' }
            @{ Name = 'une affectation dans un bloc appelé par &'; Call = 'Invoke-Pester -Path .\t.Tests.ps1'; After = '& { $p = "a" }; Out-File -FilePath $p' }
            @{ Name = 'une affectation dans un try'; Call = 'Invoke-Pester -Path .\t.Tests.ps1'; After = 'try { Get-X; $p = "a" } catch {}; Out-File -FilePath $p' }
            @{ Name = 'une variable de boucle lue après la boucle'; Call = 'Invoke-Pester -Path .\t.Tests.ps1'; After = 'foreach ($p in (Get-ChildItem .\none*)) { }; Out-File -FilePath $p' }
            @{ Name = 'un élément écrit dans la table de Pester'; Call = 'Invoke-Pester -Path .\t.Tests.ps1'; After = '$d["x"] = 1' }
        ) {
            $file = Write-GuardFixture 'bad-form.ps1' ('$p = "out.txt"' + "`n" + $Call + "`n" + $After + "`n")
            @(Get-PesterInlineScopeFinding -Path $file).Count | Should -Be 1
        }

        It "analyse aussi un module .psm1" {
            $null = Write-GuardFixture 'mod/bad.psm1' @'
function Invoke-ModSuite {
    $p = 'x'
    Invoke-Pester -Path .\t.Tests.ps1 -Output None
    Out-File -FilePath $p
}
'@
            $folder = Join-Path $script:TempRoot 'mod'
            @(Get-PesterInlineScopeFinding -Path $folder).Count | Should -Be 1
            @(Get-PesterInlineScopeFinding -Path (Join-Path $folder 'bad.psm1')).Count | Should -Be 1
        }
    }

    Context "N'alerte pas à tort" {

        It "un `$p dans un here-string de fixture n'est pas une variable" {
            # Here-string double : le terminateur interne du fixture est un '@,
            # qui ne ferme pas un here-string @"..."@.
            $file = Write-GuardFixture 'here-string.ps1' @"
`$shim = @'
`$p = `$line.Split('|')
'@
[IO.File]::WriteAllText((Join-Path `$PWD 'gh.ps1'), `$shim)
Invoke-Pester -Path .\t.Tests.ps1 -Output None
"@
            @(Get-PesterInlineScopeFinding -Path $file).Count | Should -Be 0
        }

        It "un `$p dans un commentaire n'est pas une variable" {
            $file = Write-GuardFixture 'comment.ps1' @'
Invoke-Pester -Path .\t.Tests.ps1 -Output None
# $p est le chemin de sortie dans l'ancienne version
Write-Host 'done'
'@
            @(Get-PesterInlineScopeFinding -Path $file).Count | Should -Be 0
        }

        It "une variable lue dans une autre portée que l'appel n'est pas contaminée" {
            $file = Write-GuardFixture 'other-scope.ps1' @'
function Invoke-Suite { Invoke-Pester -Path .\t.Tests.ps1 -Output None }
function Save-Report { Out-File -FilePath $p -InputObject 'x' }
Invoke-Suite
Save-Report
'@
            @(Get-PesterInlineScopeFinding -Path $file).Count | Should -Be 0
        }

        It "une réaffectation entre l'appel et la lecture neutralise la contamination" {
            $file = Write-GuardFixture 'neutralised.ps1' @'
$p = 'before.txt'
Invoke-Pester -Path .\t.Tests.ps1 -Output None
$p = 'after.txt'
Out-File -FilePath $p -InputObject 'x'
'@
            @(Get-PesterInlineScopeFinding -Path $file).Count | Should -Be 0
        }

        It "n'alerte pas sur <Name>" -ForEach @(
            @{ Name = 'une réaffectation typée'; After = '[string]$p = "a"; Out-File -FilePath $p' }
            @{ Name = 'une réaffectation lue dans un bloc plus profond'; After = '$p = "a"; if ($x) { Out-File -FilePath $p }' }
            @{ Name = 'une variable de boucle lue dans sa boucle'; After = 'foreach ($p in 1..2) { Out-File -FilePath $p }' }
            @{ Name = 'un paramètre lu dans son bloc'; After = '1..2 | ForEach-Object { param($p) Out-File -FilePath $p }' }
            @{ Name = 'une variable d''environnement du même nom'; After = 'Write-Output $env:p' }
        ) {
            $file = Write-GuardFixture 'good-form.ps1' ('$p = "out.txt"' + "`nInvoke-Pester -Path .\t.Tests.ps1`n" + $After + "`n")
            @(Get-PesterInlineScopeFinding -Path $file).Count | Should -Be 0
        }

        It "une lecture avant l'appel n'est pas signalée" {
            $file = Write-GuardFixture 'read-before-call.ps1' @'
$p = 'before.txt'
Write-Host $p
Invoke-Pester -Path .\t.Tests.ps1 -Output None
'@
            @(Get-PesterInlineScopeFinding -Path $file).Count | Should -Be 0
        }

        It "une mention d'Invoke-Pester dans une chaîne n'est pas un appel" {
            $file = Write-GuardFixture 'string-mention.ps1' @'
$source = Get-Content -Raw .\run-pester-tests.ps1
if ($source -notmatch 'Invoke-Pester') { throw 'launcher lost its call' }
$p = 'r.txt'
Out-File -FilePath $p -InputObject 'x'
'@
            @(Get-PesterInlineScopeFinding -Path $file).Count | Should -Be 0
        }

        It "un fichier sans appel inline est ignoré même s'il utilise `$p et `$d" {
            $file = Write-GuardFixture 'no-call.ps1' @'
$p = 'r.txt'
$d = @{ a = 1 }
Out-File -FilePath $p -InputObject ($d | Out-String)
'@
            @(Get-PesterInlineScopeFinding -Path $file).Count | Should -Be 0
        }

        It "un fichier illisible pour l'AST est sauté, et signalé seulement sur demande" {
            $file = Write-GuardFixture 'broken.ps1' @'
Invoke-Pester -Path .\t.Tests.ps1
function Broken( {
    $p = }
'@
            @(Get-PesterInlineScopeFinding -Path $file).Count | Should -Be 0
            $reported = @(Get-PesterInlineScopeFinding -Path $file -IncludeUnparsable)
            $reported.Count | Should -Be 1
            $reported[0].Unparsable | Should -Be $true
        }
    }

    Context "Le parcours n'entre ni dans les sous-modules, ni dans les worktrees voisins, ni dans le bruit" {

        BeforeAll {
            $bad = @'
$p = 'x'
Invoke-Pester -Path .\t.Tests.ps1 -Output None
Out-File -FilePath $p
'@
            $null = Write-GuardFixture 'walk/bad-root.ps1' $bad
            $null = Write-GuardFixture 'walk/vendor/sub/bad-submodule.ps1' $bad
            $null = Write-GuardFixture 'walk/.claude/worktrees/wt-x/bad-worktree.ps1' $bad
            $null = Write-GuardFixture 'walk/.claude/configs/bad-config.ps1' $bad
            $null = Write-GuardFixture 'walk/node_modules/pkg/bad-node.ps1' $bad
            $null = Write-GuardFixture 'walk/outputs/bad-outputs.ps1' $bad
            $null = Write-GuardFixture 'walk/.tmp/bad-tmp.ps1' $bad
            # Chemin de sous-module a plusieurs segments : le runner POSIX doit
            # le reconnaitre aussi (c'est la forme reelle, mcps/external/...).
            $gitmodules = @'
[submodule "sub"]
	path = vendor/sub
'@
            [System.IO.File]::WriteAllText((Join-Path $script:TempRoot 'walk/.gitmodules'), $gitmodules, [System.Text.UTF8Encoding]::new($false))
            $script:WalkFindings = @(Get-PesterInlineScopeFinding -Path (Join-Path $script:TempRoot 'walk'))
        }

        It "signale le fichier fautif à la racine et sous .claude (hors worktrees)" {
            $files = @($script:WalkFindings | ForEach-Object { $_.File } | Sort-Object -Unique)
            ($files -join ' | ') | Should -Be '.claude/configs/bad-config.ps1 | bad-root.ps1'
        }

        It "ignore le sous-module, le worktree voisin, node_modules, outputs et .tmp" {
            $files = @($script:WalkFindings | ForEach-Object { $_.File })
            $files | Should -Not -Contain 'vendor/sub/bad-submodule.ps1'
            $files | Should -Not -Contain '.claude/worktrees/wt-x/bad-worktree.ps1'
            $files | Should -Not -Contain 'node_modules/pkg/bad-node.ps1'
            $files | Should -Not -Contain 'outputs/bad-outputs.ps1'
            $files | Should -Not -Contain '.tmp/bad-tmp.ps1'
        }
    }

    Context "Le mécanisme mesuré : l'appel inline contamine, le processus fils non" {

        BeforeAll {
            $script:ReproDir = Join-Path $script:TempRoot 'repro'
            New-Item -ItemType Directory -Path $script:ReproDir -Force | Out-Null
            $trivial = "Describe 'trivial' { It 'passes' { `$true | Should -BeTrue } }`n"
            [System.IO.File]::WriteAllText((Join-Path $script:ReproDir 't.Tests.ps1'), $trivial, [System.Text.UTF8Encoding]::new($false))
        }

        It "Invoke-Pester inline : la contamination suit la version de Pester (fuité jusqu'à 6.2.0, corrigée en 6.3.0)" -Skip:(-not $script:HostExe) {
            $inline = @'
$p = 'my-output.txt'
$d = 'my-data'
Import-Module Pester -ErrorAction Stop
Write-Output "V=$(((Get-Module Pester).Version | Sort-Object -Descending | Select-Object -First 1))"
Invoke-Pester -Path (Join-Path $PSScriptRoot 't.Tests.ps1') -Output None
Write-Output "P=$p"
Write-Output "D=$($d.GetType().Name)"
'@
            $inlinePath = Join-Path $script:ReproDir 'inline.ps1'
            [System.IO.File]::WriteAllText($inlinePath, $inline, [System.Text.UTF8Encoding]::new($false))
            $out = @(& $script:HostExe -NoProfile -NonInteractive -File $inlinePath 2>&1 | ForEach-Object { "$_" })

            $vLine = ($out | Where-Object { $_ -like 'V=*' } | Select-Object -First 1)
            $pLine = ($out | Where-Object { $_ -like 'P=*' } | Select-Object -First 1)
            $dLine = ($out | Where-Object { $_ -like 'D=*' } | Select-Object -First 1)
            $pesterVersion = [version]($vLine -replace '^V=', '')

            if ($pesterVersion -lt [version]'6.3.0') {
                # Pester fuit la portee de l'appelant : $p devient le chemin du
                # module, $d la table de donnees.
                $pLine | Should -BeLike 'P=*Pester.ScriptScope.ps1*'
                $dLine | Should -Be 'D=Hashtable'
            } else {
                # Pester 6.3.0 isole la portee : plus aucune contamination.
                $pLine | Should -Be 'P=my-output.txt'
                $dLine | Should -Be 'D=String'
            }
        }

        It "un lanceur en processus fils laisse les variables du parent intactes" -Skip:(-not $script:HostExe) {
            # Regle valable quelle que soit la version de Pester : l'isolation par
            # processus reste la defense durable, l'inline n'etant sur que sur
            # les Pester qui fuient (<= 6.2.0).
            $child = @'
Import-Module Pester -ErrorAction Stop
Invoke-Pester -Path (Join-Path $PSScriptRoot 't.Tests.ps1') -Output None
exit 0
'@
            $childPath = Join-Path $script:ReproDir 'child.ps1'
            [System.IO.File]::WriteAllText($childPath, $child, [System.Text.UTF8Encoding]::new($false))

            $p = 'my-output.txt'
            $d = 'my-data'
            & $script:HostExe -NoProfile -NonInteractive -File $childPath | Out-Null

            $p | Should -Be 'my-output.txt'
            $d | Should -Be 'my-data'
        }
    }

    Context "Garde de non-régression sur le dépôt" {

        It "aucun script du dépôt ne lit `$p / `$d après un Invoke-Pester inline" {
            $findings = @(Get-PesterInlineScopeFinding -Path $projectRoot)
            if ($findings.Count -gt 0) {
                $findings | Format-Table File, Line, Variable, VariableLine, Scope -AutoSize | Out-String | Write-Host
            }
            $findings.Count | Should -Be 0
        }

        It "le lanceur officiel run-pester-tests.ps1 reste hors de portée du garde" {
            $launcher = Join-Path $projectRoot 'scripts/testing/run-pester-tests.ps1'
            $source = Get-Content -LiteralPath $launcher -Raw
            $source | Should -Match 'Invoke-Pester'
            @(Get-PesterInlineScopeFinding -Path $launcher).Count | Should -Be 0
        }

        It "la CLI rend exit 1 sur un fichier fautif" {
            $cli = Join-Path $projectRoot 'scripts/diagnostic/check-pester-inline-scope.ps1'
            $bad = Write-GuardFixture 'cli-bad.ps1' @'
$p = 'x'
Invoke-Pester -Path .\t.Tests.ps1 -Output None
Out-File -FilePath $p
'@
            $exe = if ($script:HostExe) { $script:HostExe } else { 'powershell.exe' }

            $badOutput = @(& $exe -NoProfile -NonInteractive -File $cli -Path $bad 2>&1 | ForEach-Object { "$_" })
            $LASTEXITCODE | Should -Be 1
            ($badOutput -join "`n") | Should -BeLike '*VIOLATION*cli-bad.ps1*'
        }

        It "la CLI rend exit 2, jamais OK, quand elle n'a rien analysé" {
            $cli = Join-Path $projectRoot 'scripts/diagnostic/check-pester-inline-scope.ps1'
            $text = Write-GuardFixture 'empty/readme.txt' 'x'
            $exe = if ($script:HostExe) { $script:HostExe } else { 'powershell.exe' }

            foreach ($target in @((Join-Path $script:TempRoot 'does-not-exist'), (Split-Path -Parent $text))) {
                $output = @(& $exe -NoProfile -NonInteractive -File $cli -Path $target 2>&1 | ForEach-Object { "$_" })
                $LASTEXITCODE | Should -Be 2
                ($output -join "`n") | Should -BeLike 'NON MESURE*'
            }
        }
    }
}
