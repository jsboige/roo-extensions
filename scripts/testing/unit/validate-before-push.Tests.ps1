# Tests unitaires pour scripts/mcp/validate-before-push.ps1 (#5103)
#
# Le garde lisait la ligne "Tests" en brut (colorisee -> aucun match),
# retenait la ligne Duration (motif non ancre, insensible a la casse) et
# concluait "bruit IPC benin" sur des erreurs non interceptees. Temoins :
# sorties vitest 3.2.4 telles que mesurees le 03/12 et le 13/12 (codes ANSI
# inclus), plus le cas vert qui doit rester vert.
#
# Syntaxe Pester v5 - execute en CI par le job unit-pester (#3216) via
# scripts/testing/run-pester-tests.ps1. Portable pwsh Windows ET Linux :
# fixtures via [IO.Path]::GetTempPath(), UTF-8 sans BOM, sous-process avec
# l'hote courant.
#
# Usage:
#   pwsh -NoProfile -Command "Invoke-Pester -Path ./scripts/testing/unit/validate-before-push.Tests.ps1 -Output Detailed"

$projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path

BeforeAll {
    $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
    $script:GuardPath = Join-Path $projectRoot "scripts/mcp/validate-before-push.ps1"
    . $script:GuardPath

    $script:TempRoot = Join-Path ([System.IO.Path]::GetTempPath()) "validate-before-push-tests-$(Get-Random)"
    New-Item -ItemType Directory -Path $script:TempRoot -Force | Out-Null

    $esc = [char]27

    # Arbre ROUGE colorise : la ligne Tests n'est pas matchable en brut, et la
    # ligne Duration (tests 8ms, minuscule) est la derniere correspondance.
    $script:RedTree = @"
${esc}[31m FAIL ${esc}[39msrc/foo.test.ts > adds
${esc}[31m⎯⎯⎯⎯⎯⎯ Failed Tests 1 ⎯⎯⎯⎯⎯⎯${esc}[39m

 FAIL  src/foo.test.ts > adds
AssertionError: expected 1 to be 2

${esc}[2m Test Files ${esc}[22m ${esc}[1m${esc}[31m1 failed${esc}[39m${esc}[22m ${esc}[90m(1)${esc}[39m
${esc}[2m      Tests ${esc}[22m ${esc}[1m${esc}[31m1 failed${esc}[39m${esc}[22m ${esc}[90m(1)${esc}[39m
${esc}[2m   Duration ${esc}[22m 1.08s${esc}[2m (transform 60ms, setup 0ms, collect 37ms, tests 8ms, environment 0ms, prepare 483ms)${esc}[22m
"@

    # Temoin demande par #5103 : 0 failed, mais une exception a echappe aux
    # tests (backend PostgreSQL mort le 13/12). Ce n'est pas du bruit IPC.
    $script:UnhandledErrors = @"
${esc}[2m Test Files ${esc}[22m ${esc}[1m${esc}[32m1 passed${esc}[39m${esc}[22m ${esc}[90m(1)${esc}[39m
${esc}[2m      Tests ${esc}[22m ${esc}[1m${esc}[32m4 passed${esc}[39m${esc}[22m ${esc}[90m(4)${esc}[39m
${esc}[2m     Errors ${esc}[22m ${esc}[1m${esc}[31m1 error${esc}[39m${esc}[22m
${esc}[2m   Duration ${esc}[22m 1.08s${esc}[2m (transform 60ms, setup 0ms, collect 37ms, tests 8ms, environment 0ms, prepare 483ms)${esc}[22m

${esc}[31m⎯⎯⎯⎯⎯⎯ Unhandled Errors ⎯⎯⎯⎯⎯⎯${esc}[39m

Vitest caught 1 unhandled error during the test run.
This might cause false positive tests.

${esc}[31m⎯⎯⎯⎯⎯⎯ Unhandled Error ⎯⎯⎯⎯⎯⎯⎯${esc}[39m
Error: Connection terminated unexpectedly
    at Client.<anonymous> (src/db.test.ts:1:1)
"@

    # Ligne de resume seule, sans bloc : isole le second motif.
    $script:ErrorsRowOnly = @"
 Test Files  1 passed (1)
      Tests  1 passed (1)
     Errors  2 errors
   Duration  1.00s
"@

    # Arbre vert : sert au cas IPC benin (exit 1, 0 failed, aucune erreur
    # non interceptee) et au cas nominal exit 0.
    $script:GreenTree = @"
${esc}[2m Test Files ${esc}[22m ${esc}[1m${esc}[32m3 passed${esc}[39m${esc}[22m ${esc}[90m(3)${esc}[39m
${esc}[2m      Tests ${esc}[22m ${esc}[1m${esc}[32m500 passed${esc}[39m${esc}[22m ${esc}[90m(500)${esc}[39m
${esc}[2m   Duration ${esc}[22m 12.34s${esc}[2m (transform 3s, setup 0ms, collect 2s, tests 8ms, environment 0ms, prepare 483ms)${esc}[22m
"@

    # Aucun resume : vitest a casse avant de rendre un verdict (fail-closed).
    $script:NoSummary = @"
Error: Cannot find module 'vitest'
    at Module._resolveFilename (node:internal/modules/cjs/loader:1:1)
"@

    function New-VitestLog {
        param([string]$Name, [string]$Content)
        $path = Join-Path $script:TempRoot $Name
        [System.IO.File]::WriteAllText($path, $Content, [System.Text.UTF8Encoding]::new($false))
        return $path
    }

    # Sous-process sur l'hote courant : le vrai exit code du garde, pas une
    # valeur de retour de fonction. -ExecutionPolicy n'existe que sur Windows.
    function Invoke-GuardWithLog {
        param([string]$LogPath, [int]$VitestExit)
        $hostExe = (Get-Process -Id $PID).Path
        $argv = @('-NoProfile')
        if ($env:OS -eq 'Windows_NT') { $argv += @('-ExecutionPolicy', 'Bypass') }
        $argv += @('-File', $script:GuardPath, '-SimulateVitestLog', $LogPath, '-SimulateVitestExit', "$VitestExit")
        & $hostExe @argv *> $null
        return $LASTEXITCODE
    }
}

AfterAll {
    Remove-Item $script:TempRoot -Recurse -Force -ErrorAction SilentlyContinue
}

Describe "validate-before-push: verdict vitest (#5103)" {

    It "bloque un arbre rouge colorise (ligne Tests lue, pas Duration)" {
        $log = New-VitestLog 'red.log' $script:RedTree
        (Invoke-GuardWithLog -LogPath $log -VitestExit 1) | Should -Be 1
    }

    It "bloque 0 failed avec un bloc Unhandled Errors - le temoin de #5103" {
        $log = New-VitestLog 'unhandled.log' $script:UnhandledErrors
        (Invoke-GuardWithLog -LogPath $log -VitestExit 1) | Should -Be 1
    }

    It "bloque la ligne de resume Errors  N error(s) seule" {
        $log = New-VitestLog 'errors-row.log' $script:ErrorsRowOnly
        (Invoke-GuardWithLog -LogPath $log -VitestExit 1) | Should -Be 1
    }

    It "garde le bruit IPC benin : arbre vert, exit 1, sans erreur non interceptee" {
        $log = New-VitestLog 'green-ipc.log' $script:GreenTree
        (Invoke-GuardWithLog -LogPath $log -VitestExit 1) | Should -Be 0
    }

    It "laisse passer un arbre vert, exit 0" {
        $log = New-VitestLog 'green.log' $script:GreenTree
        (Invoke-GuardWithLog -LogPath $log -VitestExit 0) | Should -Be 0
    }

    It "bloque quand aucun resume Tests n'existe (fail-closed conserve)" {
        $log = New-VitestLog 'no-summary.log' $script:NoSummary
        (Invoke-GuardWithLog -LogPath $log -VitestExit 1) | Should -Be 1
    }
}

Describe "validate-before-push: detection unitaire (#5103)" {

    It "reconnait le bloc Unhandled Errors et la ligne Errors, codes ANSI compris" {
        $plainBlock = ConvertTo-PlainText -Output @($script:UnhandledErrors)
        Test-VitestUnhandledErrors -PlainText $plainBlock | Should -BeTrue

        $plainRow = ConvertTo-PlainText -Output @($script:ErrorsRowOnly)
        Test-VitestUnhandledErrors -PlainText $plainRow | Should -BeTrue
    }

    It "ne signale rien sur un arbre vert" {
        $plain = ConvertTo-PlainText -Output @($script:GreenTree)
        Test-VitestUnhandledErrors -PlainText $plain | Should -BeFalse
    }
}