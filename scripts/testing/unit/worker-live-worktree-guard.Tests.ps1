# Tests unitaires -- gardes #5289 de Remove-NestedSubmoduleWorktrees
#
# Mesure (ai-01, 2026-12-10, worker-20261210-114411.log l.41-42) : le worker a retire
# D:/Production/nbcoder/harness-04778b19 -- worktree detachee propre de mcps/internal,
# parent worktree absent -- pendant qu'un scheduler python tournait DEPUIS cet arbre.
# Un `git status --porcelain` propre ne dit rien de ca ; le retrait en --force a
# detruit le code sous les pieds du processus vivant (premier grain = FileNotFoundError).
# Meme arbre perdu le 07/12 (D:/vllm/.tmp/mcps-sched-2069b).
#
# Les deux protections ajoutees :
#   1. `git worktree lock` (ligne `locked` du porcelain) -- le chemin explicite par
#      lequel un proprietaire protege un arbre de production ;
#   2. avant retrait, refuser un arbre reference par la ligne de commande d'un
#      processus vivant (Get-WorktreeLiveProcesses, Win32_Process).
#
# Syntaxe Pester v5 -- execute en CI par le job `unit-pester` via
# scripts/testing/run-pester-tests.ps1. Assertions statiques sur le texte du worker
# (portables pwsh Windows ET Linux) + deux cas comportementaux du helper, Windows only.
#
# Usage:
#   pwsh -NoProfile -Command "Invoke-Pester -Path ./scripts/testing/unit/worker-live-worktree-guard.Tests.ps1 -Output Detailed"

BeforeAll {
    $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
    $workerScript = Join-Path $projectRoot "scripts/scheduling/start-claude-worker.ps1"
    $script:content = Get-Content $workerScript -Raw

    # Fenetre = corps de Remove-NestedSubmoduleWorktrees : un motif ailleurs dans le
    # worker ne doit pas pouvoir faire passer ces tests.
    $fnPos = $script:content.IndexOf('function Remove-NestedSubmoduleWorktrees')
    $script:fnBody = if ($fnPos -ge 0) { $script:content.Substring($fnPos) } else { '' }
    $nextFn = $script:fnBody.IndexOf("`nfunction ", 1)
    if ($nextFn -gt 0) { $script:fnBody = $script:fnBody.Substring(0, $nextFn) }

    # Helper sous test, extrait par AST -- le worker de 5 700+ lignes n'est jamais execute.
    $tokens = $null
    $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($workerScript, [ref]$tokens, [ref]$errors)
    $fn = $ast.FindAll({
        param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
            $node.Name -eq 'Get-WorktreeLiveProcesses'
    }, $true) | Select-Object -First 1
    if ($fn) { Invoke-Expression $fn.Extent.Text }

    $script:HostIsWindows = ($PSVersionTable.PSEdition -eq 'Desktop') -or ($PSVersionTable.Platform -eq 'Win32NT')
}

Describe "Worker - gardes #5289 : un arbre verrouille ou en cours d'execution survit" {

    Context "La fonction ciblee existe et est bien isolee" {

        It "Doit definir Remove-NestedSubmoduleWorktrees" {
            ($script:content -match 'function Remove-NestedSubmoduleWorktrees') | Should -Be $true
        }

        It "Le corps isole doit contenir le retrait en --force (sinon la fenetre est fausse)" {
            ($script:fnBody -match 'worktree remove --force ""\$smWtPath""') | Should -Be $true
        }

        It "Doit definir Get-WorktreeLiveProcesses (sonde de processus vivants)" {
            ($script:content -match 'function Get-WorktreeLiveProcesses') | Should -Be $true
        }
    }

    Context "Protection 1 -- git worktree lock" {

        It "Doit lire les lignes 'locked' du porcelain du sous-module" {
            ($script:fnBody -match "'\^locked\\b") | Should -Be $true
        }

        It "Doit construire la table des arbres verrouilles" {
            ($script:fnBody -match '\$smLocked\[') | Should -Be $true
        }

        It "Doit sauter un arbre verrouille au lieu de le retirer" {
            ($script:fnBody -match '\$smLocked\.ContainsKey\(\$normalizedSmWt\)') | Should -Be $true
            ($script:fnBody -match 'LOCKED submodule worktree') | Should -Be $true
        }
    }

    Context "Protection 2 -- processus vivant reference par l'arbre" {

        It "Doit interroger les processus vivants avant de conclure a l'orphelin" {
            ($script:fnBody -match 'Get-WorktreeLiveProcesses -Path \$smWtPath') | Should -Be $true
            ($script:fnBody -match 'IN USE submodule worktree') | Should -Be $true
        }

        It "Doit sauter l'arbre en usage au lieu de le retirer" {
            $guardPos = $script:fnBody.IndexOf('Get-WorktreeLiveProcesses -Path $smWtPath')
            $guardPos | Should -BeGreaterThan 0
            $window = $script:fnBody.Substring($guardPos, 520)
            ($window -match 'continue') | Should -Be $true
        }

        It "Doit restaurer ErrorActionPreference sur le chemin du saut" {
            $guardPos = $script:fnBody.IndexOf('Get-WorktreeLiveProcesses -Path $smWtPath')
            $window = $script:fnBody.Substring($guardPos, 520)
            ($window -match '\$ErrorActionPreference = \$prevPref') | Should -Be $true
        }

        It "La sonde est Windows-only et nominative (Win32_Process, exclusion de son propre pid)" {
            ($script:content -match 'Get-CimInstance Win32_Process') | Should -Be $true
            ($script:content -match 'PSEdition -eq ''Desktop''') | Should -Be $true
            ($script:content -match '\$proc\.ProcessId -eq \$PID') | Should -Be $true
        }

        It "Un echec de la sonde doit bloquer le retrait (fail-closed, rx#5405)" {
            # Le catch pose un sentinelle (ProcessId -1) et le appelant refuse sur elle.
            ($script:content -match "ProcessId = -1; Name = 'probe-failed'") | Should -Be $true
            ($script:fnBody -match '\$_\.ProcessId -eq -1') | Should -Be $true
            ($script:fnBody -match 'NOT removed \(probe failed') | Should -Be $true
        }
    }

    Context "L'ordre est ce qui protege" {

        It "Parent vivant (#2501) reste le premier filtre, puis verrou, puis salete, puis usage" {
            $parentPos = $script:fnBody.IndexOf('has valid parent')
            $lockedPos = $script:fnBody.IndexOf('$smLocked.ContainsKey($normalizedSmWt)')
            $dirtyPos  = $script:fnBody.IndexOf('$smWtStatusRc -eq 0 -and')
            $livePos   = $script:fnBody.IndexOf('Get-WorktreeLiveProcesses -Path $smWtPath')
            $parentPos | Should -BeGreaterThan 0
            $lockedPos | Should -BeGreaterThan $parentPos
            $dirtyPos  | Should -BeGreaterThan $lockedPos
            $livePos   | Should -BeGreaterThan $dirtyPos
        }

        It "Le WARN 'Removing' ne doit etre emis qu'APRES tous les gardes" {
            $livePos   = $script:fnBody.IndexOf('Get-WorktreeLiveProcesses -Path $smWtPath')
            $removeLog = $script:fnBody.IndexOf('ORPHAN SUBMODULE WORKTREE (#2123)')
            $livePos   | Should -BeGreaterThan 0
            $removeLog | Should -BeGreaterThan 0
            $livePos   | Should -BeLessThan $removeLog
        }
    }

    Context "Non-regression #2123 : un arbre PROPRE, libre et non verrouille reste retire" {

        It "Le retrait en --force doit etre conserve" {
            ($script:fnBody -match 'worktree remove --force ""\$smWtPath""') | Should -Be $true
        }
    }

    Context "Comportement de Get-WorktreeLiveProcesses (Windows seulement)" {

        It "Trouve un processus vivant qui reference le chemin, et rien pour un chemin inutilise" {
            # -Skip: est evalue a la decouverte, AVANT BeforeAll : la garde doit vivre ici.
            if (-not $script:HostIsWindows) {
                Set-ItResult -Skipped -Because 'sonde Win32_Process : Windows seulement'
                return
            }
            $marker = 'C:\wt-5289-marker-' + [guid]::NewGuid().ToString('N')
            $exeName = if ($PSVersionTable.PSEdition -eq 'Desktop') { 'powershell.exe' } else { 'pwsh.exe' }
            $exe = Join-Path $PSHOME $exeName
            $child = Start-Process -FilePath $exe -ArgumentList @(
                '-NoProfile', '-Command', "Start-Sleep -Seconds 30; <# $marker #>"
            ) -WindowStyle Hidden -PassThru
            try {
                $found = @()
                for ($i = 0; $i -lt 10 -and $found.Count -eq 0; $i++) {
                    Start-Sleep -Milliseconds 300
                    $found = @(Get-WorktreeLiveProcesses -Path $marker)
                }
                @($found | Where-Object { $_.ProcessId -eq $child.Id }).Count | Should -Be 1
            }
            finally {
                Stop-Process -Id $child.Id -Force -ErrorAction SilentlyContinue
            }

            $unused = 'C:\wt-5289-unused-' + [guid]::NewGuid().ToString('N')
            @(Get-WorktreeLiveProcesses -Path $unused).Count | Should -Be 0
        }

        It "Un echec de Get-CimInstance rend la sentinelle probe-failed, jamais une liste vide (rx#5405)" {
            if (-not $script:HostIsWindows) {
                Set-ItResult -Skipped -Because 'sonde Win32_Process : Windows seulement'
                return
            }
            Mock Get-CimInstance { throw 'CIM query failed (rx#5405 test)' }
            $probe = @(Get-WorktreeLiveProcesses -Path 'C:\wt-5289-anything')
            $probe.Count | Should -Be 1
            $probe[0].ProcessId | Should -Be -1
            $probe[0].Name | Should -Be 'probe-failed'
        }
    }
}