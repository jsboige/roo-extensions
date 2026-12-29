<#
.SYNOPSIS
    Garde jonction du cleanup unitaire F2 (`scripts/worktrees/cleanup-worktree.ps1`).

.DESCRIPTION
    `git worktree remove` SUIT une jonction et supprime l'arbre de sa CIBLE (mesure 10/10,
    PS 5.1.26100 ; 3e occurrence le 29/12 sur po-2024 : 154 fichiers suivis du serveur RSM du
    clone principal, `.env`, `build-current` et le vintage ; 398 paquets d'un arbre de
    dependances vides). Le lien oublie alors etait celui du WORKSPACE
    (`node_modules/<paquet>` -> `<dossier du paquet>`) : sa cible est hors de `node_modules/`,
    donc un deliement filtre sur les cibles sous `node_modules/` ne le couvrait pas.

    F1 et F3 delient deja par `Remove-ReparsePointsUnder` avant toute suppression ; F2 (le
    cleanup du workflow PR) ne le fait pas : c'est le trou ferme ici.

    Syntaxe Pester v5. Les assertions statiques tournent partout ; le test comportemental
    (vraies jonctions) ne tourne que sous Windows. En CI, le job `marshall-scripts-pester`
    (windows-latest) execute ce fichier en plus de `unit-pester` (ubuntu), qui saute le
    test comportemental : un test saute dans tous les jobs est nomme par `pester-census`.

.EXAMPLE
    pwsh -NoProfile -Command "Invoke-Pester -Path ./scripts/testing/unit/worktree-cleanup-f2-junction-guard.Tests.ps1 -Output Detailed"
#>

BeforeAll {
    $script:projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
    $script:cleanupScript = Join-Path $script:projectRoot "scripts/worktrees/cleanup-worktree.ps1"
    $script:src = Get-Content $script:cleanupScript -Raw

    $script:parseErrors = $null
    [System.Management.Automation.Language.Parser]::ParseFile($script:cleanupScript, [ref]$null, [ref]$parseErrors) | Out-Null
    $script:parseErrorCount = @($parseErrors).Count

    # Index des gestes : le garde doit precéder chaque suppression.
    $script:guardIndex = $script:src.IndexOf('Remove-ReparsePointsUnder -Path $targetPath')
    # Le retrait se mesure sur l'INVOCATION (le commentaire d'en-tete mentionne lui aussi la
    # commande) : c'est elle qui suit la jonction.
    $script:removeIndex = $script:src.IndexOf('cmd /c "git worktree remove')
    $script:rmIndex = $script:src.IndexOf('Remove-Item $targetPath -Recurse -Force')
}

Describe "Cleanup F2 - jonctions retirees avant toute suppression" {

    It "Le script parse sans erreur" {
        $script:parseErrorCount | Should -Be 0
    }

    It "Charge la garde des chemins (path-guards.ps1)" {
        $script:src | Should -Match 'common\\path-guards\.ps1'
    }

    It "Appelle le helper de deliement avant le retrait du worktree" {
        $script:guardIndex | Should -BeGreaterThan 0
        $script:removeIndex | Should -BeGreaterThan 0
        $script:guardIndex | Should -BeLessThan $script:removeIndex
    }

    It "Garde aussi la suppression du dossier residuel (worktree hors registre)" {
        $script:rmIndex | Should -BeGreaterThan 0
        $script:guardIndex | Should -BeLessThan $script:rmIndex
    }

    It "Refuse et ne supprime rien quand un lien survit au deliement" {
        $script:src | Should -Match '(?s)if \(-not \$links\.AllUnlinked\) \{[^}]*REFUS[^}]*exit 1'
    }

    It "Le refus cite les liens fautifs" {
        $script:src | Should -Match '\$links\.Failed -join'
    }

    It "Le retrait nu du worktree reste interdit par la regle auto-chargee" {
        $rule = Join-Path $script:projectRoot ".claude/rules/worktree-lifecycle.md"
        $ruleSrc = Get-Content $rule -Raw
        $ruleSrc | Should -Match 'Remove-ReparsePointsUnder'
        $ruleSrc | Should -Match 'jamais de `git worktree remove` NU'
    }

    It "Aucune règle auto-chargee ne prescrit le retrait nu (#5942)" {
        # 29/12 : `worktree-lifecycle.md` interdisait le retrait nu, mais l'etape 6 de
        # `pr-mandatory.md` (workflow PR) le prescrivait encore — deux regles auto-chargees se
        # contredisaient, et l'agent qui lit la regle (pas le narratif) avait le geste qui
        # detruit (3e occurrence jonction). Une regle qui nomme la commande doit porter le
        # garde : le helper, ou le renvoi a la regle qui le nomme.
        $offenders = @()
        foreach ($dir in @('.claude/rules', '.roo/rules')) {
            $dirPath = Join-Path $script:projectRoot $dir
            if (-not (Test-Path $dirPath)) { continue }
            foreach ($file in (Get-ChildItem -Path $dirPath -Filter *.md -File)) {
                $text = Get-Content $file.FullName -Raw
                if ($text -match 'git worktree remove' -and
                    $text -notmatch 'Remove-ReparsePointsUnder|worktree-lifecycle') {
                    $offenders += $file.Name
                }
            }
        }
        $offenders | Should -BeNullOrEmpty
    }

    # Garde par OS, idiome du depot : sous Windows PowerShell 5.1 `$IsWindows` n'existe
    # pas, et `-not $IsWindows` sautait ce test partout, Windows compris (mesure 29/12).
    Context "Comportement du helper (Windows)" -Skip:($env:OS -ne 'Windows_NT') {

        It "Délie le lien sans suivre sa cible" {
            $guards = Join-Path $script:projectRoot "scripts/common/path-guards.ps1"
            . $guards
            $root = Join-Path ([System.IO.Path]::GetTempPath()) ("f2-junction-" + [guid]::NewGuid().ToString('N'))
            $target = Join-Path $root "target"
            $wt = Join-Path $root "wt"
            New-Item -ItemType Directory -Path $target -Force | Out-Null
            New-Item -ItemType Directory -Path $wt -Force | Out-Null
            Set-Content -LiteralPath (Join-Path $target "precious.txt") -Value "keep me"
            $junction = Join-Path $wt "roo-state-manager"
            cmd /c "mklink /J `"$junction`" `"$target`"" | Out-Null
            try {
                $res = Remove-ReparsePointsUnder -Path $wt
                $res.AllUnlinked | Should -BeTrue
                Test-Path -LiteralPath $junction | Should -BeFalse
                Test-Path -LiteralPath (Join-Path $target "precious.txt") | Should -BeTrue
            } finally {
                if (Test-Path -LiteralPath $junction) { cmd /c "rmdir `"$junction`"" | Out-Null }
                Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
    }
}
