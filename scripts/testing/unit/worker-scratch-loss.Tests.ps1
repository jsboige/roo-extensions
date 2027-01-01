# Tests unitaires : le worker planifie ne vide pas le .tmp/ du clone principal (#6064).
#
# Defaut mesure (ai-01, 01/01/2027 06:24Z) : disque plein, un run ecrit un script de nettoyage et
# supprime 76 dossiers du .tmp/ du clone principal, celui de la session interactive. Son prompt ne
# disait pas que ce dossier n'etait pas le sien, et personne ne l'a vu avant quatre heures.
#
# Les fonctions sont celles du script livre (Import-WorkerFunctions.ps1, #5519). Pester v5.

BeforeAll {
    $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
    $script:workerScript = Join-Path $projectRoot "scripts/scheduling/start-claude-worker.ps1"

    function Write-Log { param([string]$Message, [string]$Level = 'INFO') $script:logged += "[$Level] $Message" }
    $null = . (Join-Path $PSScriptRoot 'Import-WorkerFunctions.ps1') -Name @('Add-ScratchRule', 'Get-ScratchEntryNames', 'Update-ScratchLoss')

    $tokens = $null; $errors = $null
    $script:ast = [System.Management.Automation.Language.Parser]::ParseFile($script:workerScript, [ref]$tokens, [ref]$errors)

    function Get-Calls([string]$CommandName) {
        @($script:ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $true) |
            Where-Object { $_.GetCommandName() -eq $CommandName } | Sort-Object { $_.Extent.StartOffset })
    }
    function New-Clone([string[]]$Folders) {
        $root = Join-Path ([System.IO.Path]::GetTempPath()) "worker-scratch-$([guid]::NewGuid().ToString('N'))"
        $null = New-Item -ItemType Directory -Path $root
        foreach ($f in $Folders) { $null = New-Item -ItemType Directory -Path (Join-Path $root ".tmp/$f") -Force }
        $script:roots += $root
        return $root
    }
    $script:roots = @()
}

AfterAll {
    foreach ($r in $script:roots) { Remove-Item -LiteralPath $r -Recurse -Force -ErrorAction SilentlyContinue }
}

Describe 'Worker scratch (#6064)' {
    BeforeEach {
        $script:logged = @()
        $script:ScratchLoss = @()
    }

    It 'puts the three lines in front of the task, and keeps the task last and whole' {
        $task = "Do the thing.`n=== AGENT STATUS ===`nSTATUS: success"
        $p = Add-ScratchRule -Prompt $task
        $p | Should -Match 'Delete only the files you created yourself'
        $p | Should -Match 'the `\.tmp/` of the main clone belongs to a live interactive session'
        $p | Should -Match 'Disk full: do not free space yourself'
        @($p -split "`n" | Where-Object { $_ -match '^- ' }).Count | Should -Be 3
        $p.EndsWith($task) | Should -BeTrue
    }

    It 'names in the log the entries that disappeared, even when as many were created' {
        $root = New-Clone @('c53', 'c54', 'kept')
        $before = Get-ScratchEntryNames -Root $root
        $before.Count | Should -Be 3
        Remove-Item -LiteralPath (Join-Path $root '.tmp/c53') -Recurse
        Remove-Item -LiteralPath (Join-Path $root '.tmp/c54') -Recurse
        $null = New-Item -ItemType Directory -Path (Join-Path $root '.tmp/new1'), (Join-Path $root '.tmp/new2')

        Update-ScratchLoss -Before $before -Root $root

        @($script:ScratchLoss | Sort-Object) | Should -Be @('c53', 'c54')
        $script:logged.Count | Should -Be 1
        $script:logged[0] | Should -Match '^\[WARN\].*2 of the 3 entries'
        $script:logged[0] | Should -Match 'c53'
    }

    It 'sees the whole folder go' {
        $root = New-Clone @('only')
        $before = Get-ScratchEntryNames -Root $root
        Remove-Item -LiteralPath (Join-Path $root '.tmp') -Recurse
        Update-ScratchLoss -Before $before -Root $root
        $script:ScratchLoss.Count | Should -Be 1
    }

    It 'says nothing when nothing disappeared, when the folder never existed, or when nothing was measured' {
        $root = New-Clone @('a')
        $before = Get-ScratchEntryNames -Root $root
        $null = New-Item -ItemType Directory -Path (Join-Path $root '.tmp/b')
        Update-ScratchLoss -Before $before -Root $root

        $bare = New-Clone @()
        Update-ScratchLoss -Before (Get-ScratchEntryNames -Root $bare) -Root $bare
        Update-ScratchLoss -Before $null -Root $root

        $script:ScratchLoss.Count | Should -Be 0
        $script:logged.Count | Should -Be 0
    }

    It 'every model run of the main flow carries the rule and is measured against the main clone' {
        $runs = @(Get-Calls 'Invoke-Claude')
        $measures = @(Get-Calls 'Update-ScratchLoss')
        $runs.Count | Should -Be 2
        $measures.Count | Should -Be $runs.Count
        $before = @(Get-Calls 'Get-ScratchEntryNames' | Where-Object { $_.Extent.Text -match '\$RepoRoot' })
        $before.Count | Should -Be 1
        $rule = @(Get-Calls 'Add-ScratchRule')
        $rule.Count | Should -Be 1
        $rule[0].Extent.StartOffset | Should -BeLessThan $runs[0].Extent.StartOffset
        $before[0].Extent.StartOffset | Should -BeLessThan $runs[0].Extent.StartOffset
        for ($i = 0; $i -lt $runs.Count; $i++) {
            $measures[$i].Extent.StartOffset | Should -BeGreaterThan $runs[$i].Extent.EndOffset
            $measures[$i].Extent.Text | Should -Match '-Root \$RepoRoot'
        }
    }

    It 'the [RESULT] comment gives the count and no name' {
        # The shipped `if` of Mark-TaskAsComplete, executed as is.
        $block = $script:ast.Find({ param($n)
                $n -is [System.Management.Automation.Language.IfStatementAst] -and
                $n.Clauses[0].Item1.Extent.Text -eq '$script:ScratchLoss.Count -gt 0' -and
                $n.Extent.Text -match 'SCRATCH_LOSS'
            }, $true)
        $block | Should -Not -BeNullOrEmpty
        $Body = '[RESULT] lane: PASS'
        $script:ScratchLoss = @('private-name-1', 'private-name-2')
        . ([scriptblock]::Create($block.Extent.Text))
        $Body | Should -Match '\[SCRATCH_LOSS\] 2 entries'
        $Body | Should -Not -Match 'private-name'

        $Body = '[RESULT] lane: PASS'
        $script:ScratchLoss = @()
        . ([scriptblock]::Create($block.Extent.Text))
        $Body | Should -Be '[RESULT] lane: PASS'
    }
}
