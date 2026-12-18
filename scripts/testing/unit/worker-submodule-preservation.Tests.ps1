# Unit tests - the phantom-pointer reset refuses a submodule that carries local work (#5386 point 3)
#
# Decision (ai-01, 18/12, issue comment 7825648792): the remise-en-place of
# Reset-PhantomSubmodulePointers ends in `reset --hard`, which preserves the
# committed tip (rescue branch #3944 / already-on-remote #5386 / delivered #5347)
# but erases uncommitted tracked changes - and the worktree removal that follows
# takes the untracked files. No real case was ever observed (#5386: read in the
# code, never replayed); this file pins the refusal BEFORE it can happen:
# refuse whenever the submodule carries local work or its state cannot be read,
# and make the refusal observable in the worker result.
#
# Three blocks:
# - structural: the guard, its placement before BOTH reset paths, and every
#   consumer surface (verdict, report, marker, shutdown, step 8);
# - verdict: the [RESULT] chain and its appendices extracted by AST and run
#   with stubbed inputs (no GitHub call) - platform neutral;
# - behavioural: the REAL Reset-PhantomSubmodulePointers on throw-away git
#   repositories (parent worktree + submodule with its own bare origin), under
#   -Skip:($env:OS -ne 'Windows_NT') - same pattern as
#   worker-rescue-delivered-content (#5464): the fleet path goes through cmd /c.
#   The throw-away repos are created under the system temp and removed in AfterAll.
#
# Positive control: removing the state guard, the refusal verdict leg, or the
# [SUBMODULE_PRESERVED] appendix must redden this file - checked by single-site
# mutation on the PR branch (scratch copies, the test file beside them).
#
# Usage:
#   pwsh -NoProfile -Command "Invoke-Pester -Path ./scripts/testing/unit/worker-submodule-preservation.Tests.ps1 -Output Detailed"

BeforeAll {
    $script:workerScript = (Resolve-Path -Path "$PSScriptRoot/../../scheduling/start-claude-worker.ps1").Path
    $tokens = $null
    $script:parseErrors = $null
    $script:ast = [System.Management.Automation.Language.Parser]::ParseFile($script:workerScript, [ref]$tokens, [ref]$script:parseErrors)
    $script:content = Get-Content $script:workerScript -Raw

    function Get-FnAst([string]$Name) {
        return $script:ast.FindAll({
            param($node)
            $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $Name
        }, $true) | Select-Object -First 1
    }
    function Get-FnText([string]$Name) {
        $fn = Get-FnAst $Name
        if ($fn) { return $fn.Extent.Text }
        return ''
    }

    $script:fnResetText    = Get-FnText 'Reset-PhantomSubmodulePointers'
    $script:fnLocalWorkText = Get-FnText 'Get-SubmoduleLocalWork'
    $script:fnNoteText     = Get-FnText 'Get-PhantomRefusalNote'
    $script:fnMarkAst      = Get-FnAst 'Mark-TaskAsComplete'
    $script:fnMarkText     = Get-FnText 'Mark-TaskAsComplete'
    $script:fnReportText   = Get-FnText 'Report-Results'
    $script:fnSaveText     = Get-FnText 'Save-PhantomRescueMarker'
    $script:fnGracefulText = Get-FnText 'Invoke-GracefulShutdown'
    $script:fnMark         = $script:fnMarkAst
    # Textes des fonctions que les Describes suivants chargent eux-memes : une
    # function definie dans le BeforeAll d'un Describe n'est pas visible de ses
    # freres (seules les variables $script: le sont) - tout passe par script-scope.
    $script:fnSha8Text     = Get-FnText 'Get-Sha8'
    $script:fnGitDirText   = Get-FnText 'Get-WorktreeGitDirPath'
    $script:fnSaveMarkerText = Get-FnText 'Save-PhantomRescueMarker'
    $script:fnOnRemoteText = Get-FnText 'Test-SubmoduleCommitOnRemote'
    $script:fnOnRemoteTipText = Get-FnText 'Test-SubmoduleCommitPresentOnRemote'
    $script:fnHeadVerdictText = Get-FnText 'Get-SubmoduleHeadDeliveryVerdict'

    # Step 8 window: the main script's final cleanup block (not a function).
    $step8Pos = $script:content.IndexOf('# 8. Cleanup worktree')
    $step8End = $script:content.IndexOf('WORKER TERMIN', $step8Pos)
    if ($step8Pos -ge 0 -and $step8End -gt $step8Pos) {
        $script:blockStep8 = $script:content.Substring($step8Pos, $step8End - $step8Pos)
    } else {
        $script:blockStep8 = ''
    }

    # The [RESULT] verdict chain (if whose first condition is `$Success -and $PrUrl`),
    # the [SUBMODULE_PRESERVED] appendix and the [CLAIMED] hold line: three separate
    # statements of Mark-TaskAsComplete, replayed in order with stubbed inputs.
    $script:verdictIf = $null
    $script:appendixIf = $null
    $script:holdIf = $null
    if ($script:fnMarkAst) {
        $markIfs = @($script:fnMarkAst.FindAll({
            param($node)
            $node -is [System.Management.Automation.Language.IfStatementAst]
        }, $true))
        $script:verdictIf = $markIfs | Where-Object {
            $_.Clauses[0].Item1.Extent.Text -eq '$Success -and $PrUrl'
        } | Select-Object -First 1
        $script:appendixIf = $markIfs | Where-Object {
            $_.Clauses[0].Item1.Extent.Text.StartsWith('$script:PhantomRescueRefused')
        } | Select-Object -First 1
        $script:holdIf = $markIfs | Where-Object {
            $_.Clauses[0].Item1.Extent.Text.StartsWith('$HoldLock')
        } | Select-Object -First 1
    }

    # The note helper needs the null-safe SHA helper; the verdict chain calls it in
    # the #3944 leg. Both are extracted from the worker, not reimplemented.
}

Describe "Worker - la remise-en-place refuse un submodule qui porte du travail local (#5386 point 3, statique)" {

    Context "La lecture d'etat precede toute decision et tout reset" {

        It "parse le worker sans erreur de syntaxe" {
            $script:parseErrors.Count | Should -Be 0
        }

        It "Doit definir Get-SubmoduleLocalWork et Get-PhantomRefusalNote" {
            ($script:content -match 'function Get-SubmoduleLocalWork') | Should -Be $true
            ($script:content -match 'function Get-PhantomRefusalNote') | Should -Be $true
            ($script:fnLocalWorkText.Length) | Should -BeGreaterThan 0
            ($script:fnNoteText.Length) | Should -BeGreaterThan 0
        }

        It "La garde lit l'etat AVANT le rev-parse de la tete et AVANT les deux reset (phantom #1156 et regression #1799)" {
            $guardPos = $script:fnResetText.IndexOf('Get-SubmoduleLocalWork -SubmodulePath')
            $revPos   = $script:fnResetText.IndexOf('rev-parse HEAD')
            $reset1   = $script:fnResetText.IndexOf('reset --hard origin/main')
            $reset2   = $script:fnResetText.IndexOf('reset --hard $BaseSha')
            $guardPos | Should -BeGreaterThan 0
            $revPos   | Should -BeGreaterThan $guardPos
            $reset1   | Should -BeGreaterThan $guardPos
            $reset2   | Should -BeGreaterThan $guardPos
        }

        It "Le refus sort de l'iteration avant tout geste : flag raison-etiquete, marqueur, continue, ERROR" {
            $guardPos = $script:fnResetText.IndexOf('if ($LocalWork.Refuse) {')
            $guardPos | Should -BeGreaterThan 0
            $refuseBlock = $script:fnResetText.Substring($guardPos)
            ($refuseBlock -match 'REFUSED remise-en-place \(#5386 point 3\)') | Should -Be $true
            ($refuseBlock -match '\$script:PhantomRescueRefused = \[pscustomobject\]') | Should -Be $true
            ($refuseBlock -match 'Save-PhantomRescueMarker -Ref') | Should -Be $true
            $flagPos = $refuseBlock.IndexOf('$script:PhantomRescueRefused = [pscustomobject]')
            $savePos = $refuseBlock.IndexOf('Save-PhantomRescueMarker -Ref')
            $contPos = $refuseBlock.IndexOf('continue')
            $revPos  = $refuseBlock.IndexOf('rev-parse HEAD')
            $flagPos | Should -BeGreaterThan 0
            $savePos | Should -BeGreaterThan $flagPos
            $contPos | Should -BeGreaterThan $savePos
            $revPos  | Should -BeGreaterThan $contPos
            ($refuseBlock -match 'Reason') | Should -Be $true
            ($refuseBlock -match '"ERROR"') | Should -Be $true
        }

        It "Le refus precede la creation de branche et le push de sauvetage (rien n'est pousse non plus)" {
            $guardPos  = $script:fnResetText.IndexOf('if ($LocalWork.Refuse) {')
            $branchPos = $script:fnResetText.IndexOf('branch -f $RescueBranch')
            $pushPos   = $script:fnResetText.IndexOf('push origin $RescueBranch')
            $guardPos  | Should -BeGreaterThan 0
            $branchPos | Should -BeGreaterThan $guardPos
            $pushPos   | Should -BeGreaterThan $guardPos
        }

        It "Le helper est fail-safe : tout ce qui n'est pas prouvablement propre refuse" {
            # Sortie git non nulle => state-unreadable ; ligne non porcelain => state-unreadable ;
            # entrees porcelain => local-work ; seul un statut vide ET lisible rend Refuse=$false.
            ($script:fnLocalWorkText -match '\$LASTEXITCODE -ne 0') | Should -Be $true
            ($script:fnLocalWorkText -match 'state-unreadable') | Should -Be $true
            ($script:fnLocalWorkText -match 'notmatch') | Should -Be $true
            ($script:fnLocalWorkText -match 'local-work') | Should -Be $true
            ($script:fnLocalWorkText -match 'Refuse = \$false') | Should -Be $true
        }

        It "Le helper reste lisible par PowerShell 5.1 (ni ?? ni ??= dans les deux fonctions)" {
            ($script:fnLocalWorkText -notmatch '\?\?') | Should -Be $true
            ($script:fnNoteText -notmatch '\?\?') | Should -Be $true
        }
    }

    Context "Le refus est observable dans le resultat du Worker" {

        It "Le verdict BLOCKED est raison-eclaire ; le cas #3944 garde son texte mot pour mot" {
            ($script:fnMarkText -match 'RefReason -eq ''local-work'' -or \$RefReason -eq ''state-unreadable''') | Should -Be $true
            ($script:fnMarkText -match 'remise-en-place of submodule') | Should -Be $true
            ($script:fnMarkText -match 'submodule work NOT preserved remotely') | Should -Be $true
            # Un seul site d'ecriture du verrou dans la branche : le compte flotte reste 3
            # (asserte par worker-rescue-submodule.Tests.ps1).
            $refusedPos = $script:fnMarkText.IndexOf('elseif ($Success -and $script:PhantomRescueRefused)')
            $noChangePos = $script:fnMarkText.IndexOf('no code changes needed')
            $refusedPos | Should -BeGreaterThan 0
            $noChangePos | Should -BeGreaterThan $refusedPos
        }

        It "L'annexe [SUBMODULE_PRESERVED] suit [RESCUE_BRANCH] et precede la ligne [CLAIMED] held" {
            $rescuePos = $script:fnMarkText.IndexOf('[RESCUE_BRANCH] #3944')
            $appendixPos = $script:fnMarkText.IndexOf('[SUBMODULE_PRESERVED] #5386 point 3')
            $holdPos = $script:fnMarkText.IndexOf('[CLAIMED] $MachineId -- held')
            $rescuePos | Should -BeGreaterThan 0
            $appendixPos | Should -BeGreaterThan $rescuePos
            $holdPos | Should -BeGreaterThan $appendixPos
        }

        It "La ligne de verrou est etendue au refus raison-etiquete (meme avec une PR livree)" {
            ($script:fnMarkText -match '\$HoldLock -or \$script:RecoveryBranchName -or \(\$script:PhantomRescueRefused -and \[string\]\$script:PhantomRescueRefused\.Reason\)') | Should -Be $true
        }

        It "Le rapport de run porte le bloc de refus, apres le bloc de sauvetage" {
            ($script:fnReportText -match 'Remise-en-place submodule REFUS') | Should -Be $true
            ($script:fnReportText -match '\(#5386 point 3\)') | Should -Be $true
            $rescuePos = $script:fnReportText.IndexOf('Travail submodule pr')
            $refusedPos = $script:fnReportText.IndexOf('Remise-en-place submodule REFUS')
            $rescuePos | Should -BeGreaterThan 0
            $refusedPos | Should -BeGreaterThan $rescuePos
        }

        It "Le marqueur persiste la raison (le run suivant lit le meme refus)" {
            ($script:fnSaveText -match 'Reason = \[string\]\$Ref\.Reason') | Should -Be $true
        }

        It "GracefulShutdown et l'etape 8 passent par Get-PhantomRefusalNote, CONSERV en tete" {
            ($script:fnGracefulText -match 'Get-PhantomRefusalNote \$script:PhantomRescueRefused') | Should -Be $true
            ($script:fnGracefulText -match 'CONSERV') | Should -Be $true
            ($script:blockStep8 -match 'Get-PhantomRefusalNote \$script:PhantomRescueRefused') | Should -Be $true
            ($script:blockStep8 -match 'CONSERV') | Should -Be $true
        }
    }
}

Describe "Worker - le verdict rend le refus lisible dans tous les cas (#5386 point 3, verdict)" {

    BeforeAll {
        Invoke-Expression $script:fnSha8Text
        Invoke-Expression $script:fnNoteText

        # Rejoue la chaine de verdict + annexe + ligne de verrou avec des entrees figees.
        # Une function definie ici n'est visible que de ce Describe et de ses Contexts :
        # la chaine, l'annexe et la ligne de verrou sont des variables $script: posees
        # dans le BeforeAll de niveau fichier.
        function Invoke-Verdict {
            param(
                [bool]$Success,
                [string]$PrUrl = $null,
                $PhantomRefused = $null
            )
            $MachineId = 'myia-test:roo-extensions'
            $HoldLock = $false
            $Body = $null
            $DeliveredArtifacts = @()
            $DeliveryReconciled = $true
            $script:PhantomRescueRefused = $PhantomRefused
            $script:RescuedSubmoduleBranches = @()
            $script:RecoveryBranchName = $null
            . ([scriptblock]::Create($script:verdictIf.Extent.Text))
            . ([scriptblock]::Create($script:appendixIf.Extent.Text))
            . ([scriptblock]::Create($script:holdIf.Extent.Text))
            [PSCustomObject]@{ Body = $Body; HoldLock = $HoldLock }
        }

        $script:DirtyRefusal = [PSCustomObject]@{
            Reason = 'local-work'; Branch = ''; Commit = ''
            Path = 'mcps/internal'; WorktreePath = 'D:\Dev\throwaway-wt'
            Detail = '2 uncommitted entries (staged, modified or untracked)'; EntryCount = 2
        }
        $script:UnreadableRefusal = [PSCustomObject]@{
            Reason = 'state-unreadable'; Branch = ''; Commit = ''
            Path = 'mcps/internal'; WorktreePath = 'D:\Dev\throwaway-wt'
            Detail = 'git status exit 128: fatal: not a git repository'; EntryCount = 1
        }
        $script:LegacyRefusal = [PSCustomObject]@{
            Branch = 'worker-rescue/github-9999-20261218-000000'
            Commit = '32a66000aaaabbbbccccddddeeeeffff00001111'
            Path = 'mcps/internal'; WorktreePath = 'D:\Dev\throwaway-wt'
        }
    }

    Context "Extraction" {

        It "definit la chaine de verdict, l'annexe et la ligne de verrou" {
            $script:verdictIf | Should -Not -BeNullOrEmpty
            $script:appendixIf | Should -Not -BeNullOrEmpty
            $script:holdIf | Should -Not -BeNullOrEmpty
        }
    }

    Context "Sans PR : BLOCKED, verrou tenu" {

        It "Travail local => BLOCKED raison-cite, annexe [SUBMODULE_PRESERVED], verrou tenu" {
            $r = Invoke-Verdict -Success $true -PhantomRefused $script:DirtyRefusal
            $r.Body | Should -Match 'BLOCKED'
            $r.Body | Should -Match "remise-en-place of submodule 'mcps/internal' REFUSED \(local-work\)"
            $r.Body | Should -Match 'nothing was reset, nothing was pushed'
            $r.Body | Should -Match '\[SUBMODULE_PRESERVED\] #5386 point 3'
            $r.Body | Should -Match 'uncommitted entries'
            $r.Body | Should -Match 'worktree kept UNTOUCHED at D:\\Dev\\throwaway-wt'
            $r.Body | Should -Match '\[CLAIMED\] myia-test:roo-extensions -- held'
            $r.HoldLock | Should -Be $true
        }

        It "Etat illisible => BLOCKED, la cause est citee" {
            $r = Invoke-Verdict -Success $true -PhantomRefused $script:UnreadableRefusal
            $r.Body | Should -Match 'REFUSED \(state-unreadable\)'
            $r.Body | Should -Match 'git status exit 128'
            $r.HoldLock | Should -Be $true
        }

        It "Flag sans Reason (run ancien / marqueur #3944) => le texte push de #3944, inchange" {
            $r = Invoke-Verdict -Success $true -PhantomRefused $script:LegacyRefusal
            $r.Body | Should -Match 'submodule work NOT preserved remotely'
            $r.Body | Should -Match "rescue branch 'worker-rescue/github-9999-20261218-000000' exists LOCALLY ONLY"
            $r.Body | Should -Match '32a66000'
            ($r.Body -match '\[SUBMODULE_PRESERVED\]') | Should -Be $false
            $r.HoldLock | Should -Be $true
        }
    }

    Context "Avec PR livree : PASS, mais le refus reste visible et le verrou tenu" {

        It "PR + travail local => PASS avec annexe et ligne held (le travail non committe attend inspection)" {
            $r = Invoke-Verdict -Success $true -PrUrl 'https://example.test/pull/1' -PhantomRefused $script:DirtyRefusal
            $r.Body | Should -Match 'PASS — PR created: https://example\.test/pull/1'
            $r.Body | Should -Match '\[SUBMODULE_PRESERVED\] #5386 point 3'
            $r.Body | Should -Match '\[CLAIMED\] myia-test:roo-extensions -- held'
            $r.HoldLock | Should -Be $false
        }

        It "PR sans refus => PASS nu, ni annexe ni ligne held (controle)" {
            $r = Invoke-Verdict -Success $true -PrUrl 'https://example.test/pull/1'
            $r.Body | Should -Match 'PASS — PR created: https://example\.test/pull/1'
            ($r.Body -match '\[SUBMODULE_PRESERVED\]') | Should -Be $false
            ($r.Body -match 'held:') | Should -Be $false
        }
    }

    Context "Get-PhantomRefusalNote - la phrase de raison" {

        It "local-work / state-unreadable / cas #3944 / marqueur seul" {
            (Get-PhantomRefusalNote $script:DirtyRefusal) | Should -Match "carries uncommitted local work"
            (Get-PhantomRefusalNote $script:UnreadableRefusal) | Should -Match 'state unreadable'
            (Get-PhantomRefusalNote $script:LegacyRefusal) | Should -Match "rescue branch 'worker-rescue/github-9999-20261218-000000' local only, commit 32a66000"
            (Get-PhantomRefusalNote $null) | Should -Be 'unknown (persisted marker)'
        }
    }
}

Describe "Worker - les VRAIES fonctions sur des depots jetables (#5386 point 3)" -Skip:($env:OS -ne 'Windows_NT') {

    BeforeAll {
        # Les fonctions REELLES du worker, chargees depuis son texte. Write-Log est remplace
        # par un capteur ; Save-PhantomRescueMarker et Get-WorktreeGitDirPath sont les vraies
        # (le marqueur dans le gitdir du worktree est un livrable de la garde).
        $script:LogLines = New-Object System.Collections.ArrayList
        function Write-Log {
            param([string]$Message, [string]$Level)
            [void]$script:LogLines.Add([pscustomobject]@{ Level = $Level; Message = $Message })
        }
        Invoke-Expression $script:fnSha8Text
        Invoke-Expression $script:fnGitDirText
        Invoke-Expression $script:fnSaveMarkerText
        Invoke-Expression $script:fnOnRemoteText
        Invoke-Expression $script:fnOnRemoteTipText
        Invoke-Expression $script:fnHeadVerdictText
        Invoke-Expression $script:fnLocalWorkText
        Invoke-Expression $script:fnResetText

        # Depots hermetiques : ni hooks globaux, ni autocrlf / signature herites de la machine.
        $script:Sandbox = Join-Path ([System.IO.Path]::GetTempPath()) "g5386-preservation-$([guid]::NewGuid().Guid.Substring(0,8))"
        New-Item -ItemType Directory -Path $script:Sandbox -Force | Out-Null
        $script:EmptyGitConfig = Join-Path $script:Sandbox 'empty.gitconfig'
        [System.IO.File]::WriteAllText($script:EmptyGitConfig, '')
        $script:prevCfgGlobal   = $env:GIT_CONFIG_GLOBAL
        $script:prevCfgNoSystem = $env:GIT_CONFIG_NOSYSTEM
        $env:GIT_CONFIG_GLOBAL   = $script:EmptyGitConfig
        $env:GIT_CONFIG_NOSYSTEM = '1'

        function Invoke-GitRaw([string]$Repo, [string[]]$GitArgs) {
            $prevEap = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            try {
                $out  = @(& git -C $Repo -c user.email=test@example.com -c user.name=test -c commit.gpgsign=false @GitArgs 2>&1 | ForEach-Object { "$_" })
                $code = $LASTEXITCODE
            } finally { $ErrorActionPreference = $prevEap }
            return [pscustomobject]@{ Code = $code; Out = $out }
        }

        function Invoke-Git([string]$Repo, [string[]]$GitArgs) {
            $r = Invoke-GitRaw $Repo $GitArgs
            if ($r.Code -ne 0) {
                throw "git -C '$Repo' $($GitArgs -join ' ') => exit $($r.Code) : $($r.Out -join ' | ')"
            }
            return $r.Out
        }

        function Set-RepoText([string]$Repo, [string]$RelativePath, [string]$Text) {
            $full = Join-Path $Repo $RelativePath
            $dir  = Split-Path -Parent $full
            if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
            [System.IO.File]::WriteAllText($full, $Text, (New-Object System.Text.UTF8Encoding($false)))
        }

        function Add-Commit([string]$Repo, [string]$RelativePath, [string]$Text, [string]$Message) {
            Set-RepoText $Repo $RelativePath $Text
            Invoke-Git $Repo @('add', '--all') | Out-Null
            Invoke-Git $Repo @('commit', '--quiet', '-m', $Message) | Out-Null
            return (@(Invoke-Git $Repo @('rev-parse', 'HEAD'))[-1]).Trim()
        }

        function Get-Head([string]$Repo) {
            return (@(Invoke-Git $Repo @('rev-parse', 'HEAD'))[-1]).Trim()
        }

        # <Sandbox>/<Nom>/remote.git : origin (bare) du submodule, main avance de deux commits
        # (base1 puis base2) ; <Nom>/parent-origin.git : origin (bare) du parent ; <Nom>/parent :
        # le depot parent, son submodule mcps/internal enregistre sur base2 ; <Nom>/wt : un
        # worktree LIE du parent (fichier .git - la vraie forme de production, celle qui porte
        # le marqueur), submodule initialise en HEAD detache sur base2.
        function New-PreservationFixture([string]$Name) {
            $root     = Join-Path $script:Sandbox $Name
            $remote   = Join-Path $root 'remote.git'
            $parentOrigin = Join-Path $root 'parent-origin.git'
            $seed     = Join-Path $root 'seed'
            $parent   = Join-Path $root 'parent'
            $wt       = Join-Path $root 'wt'
            New-Item -ItemType Directory -Path $remote, $parentOrigin, $seed, $parent -Force | Out-Null
            Invoke-Git $remote @('init', '--quiet', '--bare', '--initial-branch=main') | Out-Null
            Invoke-Git $seed @('init', '--quiet', '--initial-branch=main') | Out-Null
            Set-RepoText $seed 'base.txt' "base`n"
            Invoke-Git $seed @('add', '--all') | Out-Null
            Invoke-Git $seed @('commit', '--quiet', '-m', 'base1') | Out-Null
            $script:base1 = (@(Invoke-Git $seed @('rev-parse', 'HEAD'))[-1]).Trim()
            Set-RepoText $seed 'second.txt' "second`n"
            Invoke-Git $seed @('add', '--all') | Out-Null
            Invoke-Git $seed @('commit', '--quiet', '-m', 'base2') | Out-Null
            $base2 = (@(Invoke-Git $seed @('rev-parse', 'HEAD'))[-1]).Trim()
            Invoke-Git $seed @('remote', 'add', 'origin', $remote) | Out-Null
            Invoke-Git $seed @('push', '--quiet', 'origin', 'main') | Out-Null
            # Parent : origin + submodule enregistre sur base2 (la tete de origin/main).
            Invoke-Git $parentOrigin @('init', '--quiet', '--bare', '--initial-branch=main') | Out-Null
            Invoke-Git $parent @('init', '--quiet', '--initial-branch=main') | Out-Null
            Set-RepoText $parent 'README.txt' "parent`n"
            Invoke-Git $parent @('add', '--all') | Out-Null
            Invoke-Git $parent @('commit', '--quiet', '-m', 'parent base') | Out-Null
            Invoke-Git $parent @('remote', 'add', 'origin', $parentOrigin) | Out-Null
            Invoke-Git $parent @('push', '--quiet', 'origin', 'main') | Out-Null
            Invoke-Git $parent @('-c', 'protocol.file.allow=always', 'submodule', 'add', '--quiet', '--name', 'internal', $remote, 'mcps/internal') | Out-Null
            Invoke-Git $parent @('commit', '--quiet', '-m', 'add submodule') | Out-Null
            Invoke-Git $parent @('push', '--quiet', 'origin', 'main') | Out-Null
            # Worktree lie du parent : le submodule y est init (HEAD detache, la vraie forme).
            Invoke-Git $parent @('worktree', 'add', '--quiet', '-b', 'wt/x', $wt) | Out-Null
            Invoke-Git $wt @('-c', 'protocol.file.allow=always', 'submodule', 'update', '--init') | Out-Null
            return [pscustomobject]@{
                Remote = $remote; ParentOrigin = $parentOrigin; Seed = $seed
                Parent = $parent; Wt = $wt; Sub = (Join-Path $wt 'mcps/internal')
                Base1 = $script:base1; Base2 = $base2
            }
        }

        function Get-Messages {
            return @($script:LogLines | ForEach-Object { $_.Message })
        }

        function Reset-RunState {
            $script:LogLines.Clear()
            $script:RescuedSubmoduleBranches = @()
            $script:PhantomRescueRefused = $null
            $script:Task = [pscustomobject]@{ id = 'github-5386' }
        }
    }

    AfterAll {
        $env:GIT_CONFIG_GLOBAL   = $script:prevCfgGlobal
        $env:GIT_CONFIG_NOSYSTEM = $script:prevCfgNoSystem
        if ($script:Sandbox -and (Test-Path -LiteralPath $script:Sandbox)) {
            Remove-Item -LiteralPath $script:Sandbox -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    Context "Get-SubmoduleLocalWork - table de verite" {

        It "Propre => Refuse faux (le chemin nominal reste le chemin nominal)" {
            $Fx = New-PreservationFixture 'helper-clean'
            $state = Get-SubmoduleLocalWork -SubmodulePath $Fx.Sub
            $state.Refuse | Should -Be $false
            $state.EntryCount | Should -Be 0
        }

        It "Modifie + non suivi => local-work, compte exact" {
            $Fx = New-PreservationFixture 'helper-dirty'
            Set-RepoText $Fx.Sub 'base.txt' "modified, not committed`n"
            Set-RepoText $Fx.Sub 'untracked.txt' "never added`n"
            $state = Get-SubmoduleLocalWork -SubmodulePath $Fx.Sub
            $state.Refuse | Should -Be $true
            $state.Reason | Should -Be 'local-work'
            $state.EntryCount | Should -Be 2
        }

        It "Chemin qui n'est pas un depot => state-unreadable (echec de lecture, pas preuve de propre)" {
            $notARepo = Join-Path $script:Sandbox 'not-a-repo'
            New-Item -ItemType Directory -Path $notARepo -Force | Out-Null
            $state = Get-SubmoduleLocalWork -SubmodulePath $notARepo
            $state.Refuse | Should -Be $true
            $state.Reason | Should -Be 'state-unreadable'
        }
    }

    Context "Pointeur phantom (#1156 v2) - la vraie fonction, le vrai worktree" {

        It "Submodule SALE sur une tete non poussee => REFUS : rien reset, rien pousse, fichier sale intact, marqueur pose" {
            $Fx = New-PreservationFixture 'e2e-dirty-phantom'
            $Sub = $Fx.Sub
            # Une tete non livree (commit par-dessus base2, jamais pousse)...
            $head = Add-Commit $Sub 'src/feature.txt' "feature work, committed`n" 'phantom tip'
            # ...et du travail NON COMMITTE par-dessus : ce que `reset --hard` effacerait.
            Set-RepoText $Sub 'base.txt' "UNCOMMITTED WORK - must survive`n"
            # Precondition : le parent voit bien le pointeur bouger (majuscule M).
            (@(Invoke-Git $Fx.Wt @('status', '--porcelain')) -join "`n") | Should -Match 'M mcps/internal'

            Reset-RunState
            $resetPaths = @(Reset-PhantomSubmodulePointers -WorktreePath $Fx.Wt)

            $resetPaths | Should -BeNullOrEmpty
            (Get-Head $Sub) | Should -Be $head
            (Get-Content -LiteralPath (Join-Path $Sub 'base.txt') -Raw) | Should -Be "UNCOMMITTED WORK - must survive`n"
            $script:PhantomRescueRefused | Should -Not -BeNullOrEmpty
            $script:PhantomRescueRefused.Reason | Should -Be 'local-work'
            $script:PhantomRescueRefused.Path | Should -Be 'mcps/internal'
            $script:PhantomRescueRefused.WorktreePath | Should -Be $Fx.Wt
            $script:RescuedSubmoduleBranches.Count | Should -Be 0
            @(Invoke-Git $Fx.Remote @('for-each-ref', '--format=%(refname)', 'refs/heads/worker-rescue')) | Should -BeNullOrEmpty
            # Le marqueur vit dans le gitdir du worktree lie : le run suivant le verra aussi.
            $gitdir = Get-WorktreeGitDirPath -WorktreePath $Fx.Wt
            $markerPath = Join-Path $gitdir 'PHANTOM-RESCUE-REFUSED.json'
            (Test-Path -LiteralPath $markerPath) | Should -Be $true
            $marker = Get-Content -LiteralPath $markerPath -Raw | ConvertFrom-Json
            $marker.Reason | Should -Be 'local-work'
            $marker.Path | Should -Be 'mcps/internal'
            # Lignes de journal : le refus dit, l'erreur d'etat jamais.
            $messages = Get-Messages
            (@($messages | Where-Object { $_ -match 'REFUSED remise-en-place \(#5386 point 3\)' })) | Should -Not -BeNullOrEmpty
            (@($messages | Where-Object { $_ -match 'Reset-PhantomSubmodulePointers error' })) | Should -BeNullOrEmpty
            (@($messages | Where-Object { $_ -match 'PHANTOM POINTER DETECTED|WORK PRESERVED|RESCUE OK' })) | Should -BeNullOrEmpty
        }

        It "Submodule PROPRE sur une tete non poussee => chemin nominal inchange : sauvetage pousse, puis reset (controle)" {
            $Fx = New-PreservationFixture 'e2e-clean-phantom'
            $Sub = $Fx.Sub
            $head = Add-Commit $Sub 'src/unique.txt' "only here`n" 'unique work'

            Reset-RunState
            $resetPaths = @(Reset-PhantomSubmodulePointers -WorktreePath $Fx.Wt)

            $resetPaths | Should -Contain 'mcps/internal'
            (Get-Head $Sub) | Should -Be $Fx.Base2
            $script:PhantomRescueRefused | Should -BeNullOrEmpty
            $script:RescuedSubmoduleBranches.Count | Should -Be 1
            $script:RescuedSubmoduleBranches[0].Commit | Should -Be $head
            $remoteRescue = @(Invoke-Git $Fx.Remote @('for-each-ref', '--format=%(refname) %(objectname)', 'refs/heads/worker-rescue'))
            $remoteRescue.Count | Should -Be 1
            $remoteRescue[0] | Should -Match "^refs/heads/worker-rescue/github-5386-\d{8}-\d{6} $head$"
            $messages = Get-Messages
            (@($messages | Where-Object { $_ -match 'WORK PRESERVED \(#3944\)' })) | Should -Not -BeNullOrEmpty
            (@($messages | Where-Object { $_ -match 'REFUSED remise-en-place' })) | Should -BeNullOrEmpty
        }
    }

    Context "Regression #1799 (pointeur en retard) - la vraie fonction, le vrai worktree" {

        It "Submodule SALE et EN RETARD => REFUS : le reset --hard \$BaseSha n'efface pas le travail non committe" {
            $Fx = New-PreservationFixture 'e2e-dirty-behind'
            $Sub = $Fx.Sub
            # La tete revient sur base1 (ancetre du pointeur enregistre base2) : le chemin
            # #1799 detecte une regression et voudrait `reset --hard base2`.
            Invoke-Git $Sub @('checkout', '--quiet', $Fx.Base1) | Out-Null
            Set-RepoText $Sub 'base.txt' "UNCOMMITTED WORK - must survive`n"
            (@(Invoke-Git $Fx.Wt @('status', '--porcelain')) -join "`n") | Should -Match 'M mcps/internal'

            Reset-RunState
            $resetPaths = @(Reset-PhantomSubmodulePointers -WorktreePath $Fx.Wt)

            $resetPaths | Should -BeNullOrEmpty
            (Get-Head $Sub) | Should -Be $Fx.Base1
            (Get-Content -LiteralPath (Join-Path $Sub 'base.txt') -Raw) | Should -Be "UNCOMMITTED WORK - must survive`n"
            $script:PhantomRescueRefused | Should -Not -BeNullOrEmpty
            $script:PhantomRescueRefused.Reason | Should -Be 'local-work'
            $messages = Get-Messages
            (@($messages | Where-Object { $_ -match 'REFUSED remise-en-place \(#5386 point 3\)' })) | Should -Not -BeNullOrEmpty
            (@($messages | Where-Object { $_ -match 'REGRESSION DETECTED' })) | Should -BeNullOrEmpty
        }

        It "Submodule PROPRE et EN RETARD => chemin nominal inchange : REGRESSION DETECTED, reset sur base2 (controle)" {
            $Fx = New-PreservationFixture 'e2e-clean-behind'
            $Sub = $Fx.Sub
            Invoke-Git $Sub @('checkout', '--quiet', $Fx.Base1) | Out-Null

            Reset-RunState
            $resetPaths = @(Reset-PhantomSubmodulePointers -WorktreePath $Fx.Wt)

            $resetPaths | Should -Contain 'mcps/internal'
            (Get-Head $Sub) | Should -Be $Fx.Base2
            $script:PhantomRescueRefused | Should -BeNullOrEmpty
            $messages = Get-Messages
            (@($messages | Where-Object { $_ -match 'REGRESSION DETECTED \(#1799\)' })) | Should -Not -BeNullOrEmpty
        }
    }
}
