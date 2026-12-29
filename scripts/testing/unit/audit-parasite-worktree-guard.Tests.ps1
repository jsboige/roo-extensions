# Tests unitaires -- audit-parasite.ps1 : garde de jonction et echec de git (#5945)
#
# `git worktree remove --force` descend dans une jonction et supprime l'ARBRE DE SA CIBLE ;
# `audit-parasite.ps1 -Fix` appelait cette commande nue (les autres scripts de nettoyage
# retirent les jonctions d'abord, ou heritent de la garde de #5943). Mesure : 3 sieges
# ont perdu les fichiers de leur clone principal (po-203, po-2023 le 29/11, po-2024 le
# 29/12, #5942).
#
# Second defaut, meme bloc : `2>$null` masquait le refus de git et une commande native
# ne throw pas -- le script annoncait `[REMOVED WT]` sur un worktree que git avait refuse
# de retirer.
#
# Syntaxe Pester v5. Les assertions statiques tournent partout ; le comportement
# (vraies jonctions) ne tourne que sous Windows -- le job `marshall-scripts-pester`
# (windows-latest) le fait tourner, donc le recensement de fin de CI ne voit pas un
# test saute partout.
#
# Usage:
#   pwsh -NoProfile -Command "Invoke-Pester -Path ./scripts/testing/unit/audit-parasite-worktree-guard.Tests.ps1 -Output Detailed"

BeforeAll {
    $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
    $script:auditScript = Join-Path $projectRoot 'scripts/maintenance/audit-parasite.ps1'
    $script:auditText = Get-Content -LiteralPath $script:auditScript -Raw

    function script:New-ThrowawayRepo {
        param([Parameter(Mandatory = $true)][string]$Root)
        New-Item -ItemType Directory -Force -Path $Root | Out-Null
        & git -C $Root init -q | Out-Null
        & git -C $Root -c user.email='test@example.invalid' -c user.name='test' commit -q --allow-empty -m 'init' | Out-Null
        return $Root
    }

    function script:Invoke-AuditFix {
        param([Parameter(Mandatory = $true)][string]$Repo)
        Push-Location -LiteralPath $Repo
        try {
            # 6>&1 : Write-Host ecrit sur le flux Information
            return (& $script:auditScript -Path $Repo -StaleDays 0 -Fix 6>&1 | Out-String)
        } finally {
            Pop-Location
        }
    }
}

Describe 'audit-parasite.ps1 -- suppression de worktree (#5945)' {

    Context 'Le script' {

        It 'Charge les gardes de suppression partagees (path-guards.ps1)' {
            $script:auditText | Should -Match 'path-guards\.ps1'
        }

        It 'Retire les reparse points AVANT la suppression du worktree' {
            $guard = $script:auditText.IndexOf('Remove-ReparsePointsUnder -Path $fullPath')
            $remove = $script:auditText.IndexOf("'worktree', 'remove', `$fullPath")
            $guard | Should -BeGreaterThan 0
            $remove | Should -BeGreaterThan $guard
        }

        It 'Ne supprime rien quand un lien n a pas pu etre retire' {
            $script:auditText | Should -Match '(?s)if \(-not \$links\.AllUnlinked\) \{[^}]*nothing removed'
        }

        It 'Annonce un succes sur le code de sortie de git, pas sur son absence d exception' {
            $script:auditText | Should -Match '(?s)\$removeResult = Invoke-GitCapture'
            $script:auditText | Should -Match '(?s)if \(\$removeResult\.ExitCode -ne 0\) \{[^}]*\[FAILED WT\]'
        }

        It 'Passe les arguments a git directement, sans une couche cmd qui expanse %VAR%' {
            # git accepte % et & dans un nom de branche comme dans un chemin de
            # worktree ; cmd expanse %VAR% dans ses arguments, donc la couche cmd
            # renommait la cible et le retrait n'arrivait jamais (#5945).
            # On cherche l'INVOCATION (`& cmd /c`), pas le mot : les commentaires
            # du script citent la couche cmd pour dire pourquoi elle est bannie.
            $script:auditText | Should -Not -Match '& cmd /c'
            $script:auditText | Should -Match 'Invoke-GitCapture @\('
            $script:auditText | Should -Match '& git @Arguments'
        }
    }

    Context 'Comportement (Windows seulement : vraies jonctions et vrai git)' {

        It 'Ne detruit pas la cible d une jonation portee par le worktree' -Skip:($env:OS -ne 'Windows_NT') {
            $repo = Join-Path $TestDrive 'repo'
            $sibling = Join-Path $TestDrive 'sibling'
            New-Item -ItemType Directory -Force -Path $sibling | Out-Null
            Set-Content -LiteralPath (Join-Path $sibling 'keep.txt') -Value 'intact'
            script:New-ThrowawayRepo -Root $repo | Out-Null

            $wt = Join-Path $repo '.claude/worktrees/wt-junction'
            & git -C $repo worktree add --detach $wt | Out-Null
            $wtServer = Join-Path $wt 'servers/server'
            New-Item -ItemType Directory -Force -Path $wtServer | Out-Null
            New-Item -ItemType Junction -Path (Join-Path $wtServer 'node_modules') -Target $sibling | Out-Null

            $out = script:Invoke-AuditFix -Repo $repo

            Test-Path -LiteralPath (Join-Path $sibling 'keep.txt') |
                Should -BeTrue -Because 'la cible de la jonction ne doit pas etre supprimee par le retrait du worktree'
            $out | Should -Match '\[REMOVED WT\]'
        }

        It 'Rapporte un echec quand git refuse de retirer le worktree' -Skip:($env:OS -ne 'Windows_NT') {
            $repo = Join-Path $TestDrive 'repo-not-a-worktree'
            script:New-ThrowawayRepo -Root $repo | Out-Null

            # Un repertoire sous .claude/worktrees que git ne connait pas : git refuse.
            $orphan = Join-Path $repo '.claude/worktrees/not-a-worktree'
            New-Item -ItemType Directory -Force -Path $orphan | Out-Null
            Set-Content -LiteralPath (Join-Path $orphan 'file.txt') -Value 'x'

            $out = script:Invoke-AuditFix -Repo $repo

            $out | Should -Match '\[FAILED WT\]'
            $out | Should -Not -Match '\[REMOVED WT\]'
            Test-Path -LiteralPath $orphan | Should -BeTrue -Because 'un worktree refuse par git doit rester en place'
        }

        It 'Retire un worktree dont le chemin porte un % (une couche cmd l expanse)' -Skip:($env:OS -ne 'Windows_NT') {
            $repo = Join-Path $TestDrive 'repo-percent'
            script:New-ThrowawayRepo -Root $repo | Out-Null

            # git accepte % et & dans un chemin de worktree ; cmd expanse %VAR% dans
            # ses arguments et renommeait la cible -- le worktree ne partait jamais.
            $wt = Join-Path $repo '.claude/worktrees/wt-%PATH%'
            & git -C $repo worktree add --detach $wt | Out-Null

            $out = script:Invoke-AuditFix -Repo $repo

            $out | Should -Match '\[REMOVED WT\]'
            Test-Path -LiteralPath $wt | Should -BeFalse -Because 'le worktree au % doit etre retire, pas renomme'
        }
    }
}
