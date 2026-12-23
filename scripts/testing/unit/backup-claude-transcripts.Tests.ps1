# Tests unitaires -- purge gardee de l archiveur des transcripts Claude Code (#5084).
#
# Decision user du 03/12 : la purge automatique de Claude Code (cleanupPeriodDays)
# peut revenir, a condition que l archive soit averee. L ete 2026, la purge a
# tourne pendant que l archive etait cassee : 6 mois de conversations perdus.
# Le parametre -PurgeDays rend ce cas impossible par construction :
#   - chaque passage SUSPEND d abord la purge (cleanupPeriodDays -> 36500) ;
#   - il ne la REARME qu a la fin, et seulement si tout le delta a ete archive,
#     verifie et expedie (state.json atteste alors chaque transcript) ;
#   - un passage qui echoue ou meurt laisse donc la purge ETEINTE.
#
# Ce que ces tests epinglent, et le mutant que chacun tue :
#   1. ORDRE (AST/texte, tout OS) : suspension avant la compression, sortie 3
#      avant le rearmement, manifeste avant le rearmement. Un mutant qui arme
#      en tete de script, ou avant l expedition, echoue ici.
#   2. GARDES DU REARMEMENT (tout OS) : hors-site injoignable, absence de
#      hors-site, delta non expedie. Un mutant qui retire une garde echoue.
#   3. EXECUTION REELLE (Windows + 7z + powershell.exe 5.1, sinon sautes) :
#      premier passage sain -> arme a 30 ; passage suivant -> suspend puis
#      rearme ; hors-site injoignable -> exit 4 et purge eteinte ; -PurgeDays 0
#      -> comportement historique (reparation a 36500).
BeforeDiscovery {
    $onWindows = ($PSVersionTable.PSEdition -eq 'Desktop') -or ($IsWindows -eq $true)
    $sevenZip = $null
    if ($onWindows) {
        $cmd = Get-Command 7z.exe -ErrorAction SilentlyContinue
        if ($cmd) { $sevenZip = $cmd.Source }
        elseif ($env:ProgramFiles -and (Test-Path (Join-Path $env:ProgramFiles '7-Zip\7z.exe'))) {
            $sevenZip = Join-Path $env:ProgramFiles '7-Zip\7z.exe'
        }
    }
    $canRun = $onWindows -and $sevenZip -and (Get-Command powershell.exe -ErrorAction SilentlyContinue)
    # Evaluated at DISCOVERY: -Skip reads it before any BeforeAll runs.
    $freeDrive = $null
    if ($onWindows) {
        $freeDrive = @('Q', 'R', 'S', 'T', 'U', 'V', 'W', 'X', 'Y', 'Z') |
            Where-Object { -not (Test-Path "$($_):\") } | Select-Object -First 1
    }
}

BeforeAll {
    $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
    $scriptPath = Join-Path $projectRoot "scripts/backup/backup-claude-transcripts.ps1"
    $scriptText = Get-Content -LiteralPath $scriptPath -Raw
}

Describe 'purge gardee -- forme du script (tout OS)' {

    It '-PurgeDays existe, vaut 0 par defaut et est borne a 0..36500' {
        $ast = [System.Management.Automation.Language.Parser]::ParseFile($scriptPath, [ref]$null, [ref]$null)
        $p = $ast.ParamBlock.Parameters | Where-Object { $_.Name.VariablePath.UserPath -eq 'PurgeDays' }
        $p | Should -Not -BeNullOrEmpty
        $p.DefaultValue.Extent.Text | Should -Be '0'
        $range = $p.Attributes | Where-Object { $_.TypeName.Name -eq 'ValidateRange' }
        ($range.PositionalArguments | ForEach-Object { $_.Extent.Text }) -join ',' | Should -Be '0,36500'
    }

    It 'ordre : suspension < preconditions < compression < sortie 3 < manifeste < rearmement' {
        $suspend  = $scriptText.IndexOf('Log "SUSPEND purge')
        $preconditions = $scriptText.IndexOf('# --- 0. preconditions')
        $compress = $scriptText.IndexOf('& $SevenZip a ')
        $exit3    = $scriptText.IndexOf('exit 3')
        $arm      = $scriptText.IndexOf('Write-SettingsAtomic $json', $scriptText.IndexOf('# --- 4. manifest'))
        $manifest = $scriptText.IndexOf('$manifest = [ordered]@{')
        @($suspend, $compress, $exit3, $arm, $manifest) | ForEach-Object { $_ | Should -BeGreaterThan 0 }
        $suspend  | Should -BeLessThan $preconditions
        $preconditions | Should -BeLessThan $compress
        $compress | Should -BeLessThan $exit3
        $exit3    | Should -BeLessThan $arm
        $manifest | Should -BeLessThan $arm
    }

    It 'le rearmement est garde par le hors-site et par l expedition du delta' {
        $start = $scriptText.IndexOf('# --- 3b. purge arming')
        $end   = $scriptText.IndexOf('# --- 4. manifest')
        $start | Should -BeGreaterThan 0
        $block = $scriptText.Substring($start, $end - $start)
        $block | Should -Match 'elseif \(-not \$GDriveDir\)'
        $block | Should -Match 'elseif \(\$offsiteUnreachable\)'
        $block | Should -Match '\$changed\.Count -gt 0 -and -not \$stateAdvanced'
        $block | Should -Match 'SkipRetentionGuard'
    }

    It 'l etat ne se declare avance qu apres l ecriture de state.json' {
        $write = $scriptText.IndexOf('[System.IO.File]::WriteAllText($stateFile')
        $flag  = $scriptText.IndexOf('$stateAdvanced = $true')
        $write | Should -BeGreaterThan 0
        $flag  | Should -BeGreaterThan $write
    }
}

Describe 'purge gardee -- execution reelle sous powershell.exe (Windows + 7z)' -Skip:(-not $canRun) {

    BeforeAll {
        $sevenZipPath = (Get-Command 7z.exe -ErrorAction SilentlyContinue).Source
        if (-not $sevenZipPath) { $sevenZipPath = Join-Path $env:ProgramFiles '7-Zip\7z.exe' }
        $savedProfile = $env:USERPROFILE
        $script:fixtureRoots = New-Object System.Collections.ArrayList
        # Run-time twin of the discovery-time $freeDrive: a BeforeDiscovery variable does
        # not reach a test at run time (measured, Pester 5: reads as $null).
        $freeDrive = @('Q', 'R', 'S', 'T', 'U', 'V', 'W', 'X', 'Y', 'Z') |
            Where-Object { -not (Test-Path "$($_):\") } | Select-Object -First 1

        function New-ArchiverFixture {
            param([int]$Cleanup)
            $root = Join-Path ([System.IO.Path]::GetTempPath()) ("purge-guard-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
            $home_ = Join-Path $root 'home'
            $proj = Join-Path $home_ '.claude\projects\d--demo'
            New-Item -ItemType Directory -Path $proj -Force | Out-Null
            [void]$script:fixtureRoots.Add($root)
            Set-Content -LiteralPath (Join-Path $proj 'a1b2.jsonl') -Value @('{"type":"user","n":1}', '{"type":"assistant","n":2}') -Encoding ASCII
            $settings = @{ cleanupPeriodDays = $Cleanup; keepMe = 'yes' } | ConvertTo-Json
            [System.IO.File]::WriteAllText((Join-Path $home_ '.claude\settings.json'), $settings, (New-Object System.Text.UTF8Encoding($false)))
            [pscustomobject]@{ Root = $root; Home = $home_; Projects = (Join-Path $home_ '.claude\projects')
                               Archive = (Join-Path $root 'arch'); GDrive = (Join-Path $root 'gd') }
        }

        function Invoke-Archiver {
            param($Fx, [int]$PurgeDays, [string]$GDrive, [switch]$DryRun, [ref]$HostOut)
            if (-not $GDrive) { $GDrive = $Fx.GDrive }
            $extra = @()
            if ($DryRun) { $extra += '-WhatIf' }
            $env:USERPROFILE = $Fx.Home
            try {
                $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $scriptPath `
                    -ProjectsDir $Fx.Projects -ArchiveDir $Fx.Archive -GDriveDir $GDrive `
                    -SevenZip $sevenZipPath -PurgeDays $PurgeDays @extra 2>&1
                $code = $LASTEXITCODE
                if ($HostOut) { $HostOut.Value = ($out | Out-String) }
                return $code
            } finally { $env:USERPROFILE = $savedProfile }
        }

        function Get-Cleanup($Fx) {
            (Get-Content -LiteralPath (Join-Path $Fx.Home '.claude\settings.json') -Raw | ConvertFrom-Json).cleanupPeriodDays
        }
        function Get-Manifest($Fx) {
            Get-Content -LiteralPath (Join-Path $Fx.Archive 'manifest.json') -Raw | ConvertFrom-Json
        }
    }

    AfterAll {
        $env:USERPROFILE = $savedProfile
        # Only the roots this suite created, by name, under the temp directory.
        foreach ($r in $script:fixtureRoots) {
            if ($r -like (Join-Path ([System.IO.Path]::GetTempPath()) 'purge-guard-*')) {
                Remove-Item -LiteralPath $r -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
    }

    It 'premier passage sain : archive expediee, purge armee a 30, autres cles intactes' {
        $fx = New-ArchiverFixture -Cleanup 36500
        Invoke-Archiver -Fx $fx -PurgeDays 30 | Should -Be 0
        Get-Cleanup $fx | Should -Be 30
        (Get-Content -LiteralPath (Join-Path $fx.Home '.claude\settings.json') -Raw | ConvertFrom-Json).keepMe | Should -Be 'yes'
        @(Get-ChildItem -LiteralPath (Join-Path $fx.Home '.claude') | Where-Object { $_.Name -like 'settings.json?*' }).Name | Should -BeNullOrEmpty
        (Get-Manifest $fx).purge | Should -Be 'armed-30'
        @(Get-ChildItem -LiteralPath (Join-Path $fx.GDrive $env:COMPUTERNAME.ToLower()) -Filter 'transcripts-*.7z').Count | Should -Be 1
    }

    It 'passage suivant : suspend au demarrage puis rearme en fin de passage' {
        $fx = New-ArchiverFixture -Cleanup 36500
        Invoke-Archiver -Fx $fx -PurgeDays 30 | Should -Be 0
        Invoke-Archiver -Fx $fx -PurgeDays 30 | Should -Be 0
        Get-Cleanup $fx | Should -Be 30
        $m = Get-Manifest $fx
        $m.retention | Should -Be 'suspended-30'
        $m.purge | Should -Be 'armed-30'
        $log = Get-Content -LiteralPath (Join-Path $fx.Archive 'archive.log') -Raw
        $log | Should -Match 'SUSPEND purge for this run: cleanupPeriodDays 30 -> 36500'
        ([regex]::Matches($log, 'ARM purge')).Count | Should -Be 2
    }

    It 'precondition manquante : purge suspendue avant la sortie 2' {
        $fx = New-ArchiverFixture -Cleanup 30
        $env:USERPROFILE = $fx.Home
        try {
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $scriptPath `
                -ProjectsDir (Join-Path $fx.Root 'no-such-projects') -ArchiveDir $fx.Archive -GDriveDir $fx.GDrive `
                -SevenZip $sevenZipPath -PurgeDays 30 *> $null
            $LASTEXITCODE | Should -Be 2
        } finally { $env:USERPROFILE = $savedProfile }
        Get-Cleanup $fx | Should -Be 36500
    }

    It 'un etat local seul impose une nouvelle archive pour la destination' {
        $fx = New-ArchiverFixture -Cleanup 36500
        $env:USERPROFILE = $fx.Home
        try {
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "& '$scriptPath' -ProjectsDir '$($fx.Projects)' -ArchiveDir '$($fx.Archive)' -GDriveDir '' -SevenZip '$sevenZipPath' -PurgeDays 30" *> $null
            $LASTEXITCODE | Should -Be 0
        } finally { $env:USERPROFILE = $savedProfile }
        Get-Cleanup $fx | Should -Be 36500
        Invoke-Archiver -Fx $fx -PurgeDays 30 | Should -Be 0
        (Get-Manifest $fx).archivedThisRun | Should -Be 1
        @(Get-ChildItem -LiteralPath (Join-Path $fx.GDrive $env:COMPUTERNAME.ToLower()) -Filter 'transcripts-*.7z').Count | Should -Be 1
        (Get-Content -LiteralPath (Join-Path $fx.Archive 'state.json') -Raw | ConvertFrom-Json).__offsite | Should -Be $fx.GDrive
        Get-Cleanup $fx | Should -Be 30
    }

    It 'hors-site injoignable : sortie 4 et purge ETEINTE, meme si elle etait armee' -Skip:(-not $freeDrive) {
        # No -ForEach here: Pester appends the expanded data to the test name -- '(null)'
        # on Linux, '("Q")' on Windows -- and the Pester census keys a test by that name,
        # so one test read as two and the Linux name looked "skipped everywhere" (#5661,
        # run 51248637963). $freeDrive is recomputed in BeforeAll for the run.
        $fx = New-ArchiverFixture -Cleanup 30
        Invoke-Archiver -Fx $fx -PurgeDays 30 -GDrive "$($freeDrive):\nope\claude-transcripts" | Should -Be 4
        Get-Cleanup $fx | Should -Be 36500
        (Get-Manifest $fx).purge | Should -Be 'suspended'
        Get-Content -LiteralPath (Join-Path $fx.Archive 'archive.log') -Raw | Should -Match 'purge NOT armed: off-site unreachable'
    }

    It 'manifeste hors-site non ecrit : le manifeste local dit suspended, pas armed-30' {
        $fx = New-ArchiverFixture -Cleanup 36500
        # A directory where the off-site manifest goes: the archive copy succeeds,
        # the manifest write fails (review of #5092, observation a).
        New-Item -ItemType Directory -Path (Join-Path $fx.GDrive "$($env:COMPUTERNAME.ToLower())\manifest.json") -Force | Out-Null
        Invoke-Archiver -Fx $fx -PurgeDays 30 | Should -Be 4
        Get-Cleanup $fx | Should -Be 36500
        (Get-Manifest $fx).purge | Should -Be 'suspended'
        $log = Get-Content -LiteralPath (Join-Path $fx.Archive 'archive.log') -Raw
        $log | Should -Match 'WARN manifest not shipped'
        $log | Should -Match 'purge NOT armed: off-site unreachable'
    }

    It '-WhatIf : aucun manifeste reecrit, aucune purge armee' {
        $fx = New-ArchiverFixture -Cleanup 36500
        Invoke-Archiver -Fx $fx -PurgeDays 30 | Should -Be 0
        $before = Get-Content -LiteralPath (Join-Path $fx.Archive 'manifest.json') -Raw
        $offsite = Join-Path $fx.GDrive "$($env:COMPUTERNAME.ToLower())\manifest.json"
        $offsiteBefore = Get-Content -LiteralPath $offsite -Raw
        [System.IO.File]::WriteAllText((Join-Path $fx.Home '.claude\settings.json'),
            (@{ cleanupPeriodDays = 36500; keepMe = 'yes' } | ConvertTo-Json), (New-Object System.Text.UTF8Encoding($false)))
        $hostOut = $null
        Invoke-Archiver -Fx $fx -PurgeDays 30 -DryRun -HostOut ([ref]$hostOut) | Should -Be 0
        Get-Content -LiteralPath (Join-Path $fx.Archive 'manifest.json') -Raw | Should -Be $before
        Get-Content -LiteralPath $offsite -Raw | Should -Be $offsiteBefore
        Get-Cleanup $fx | Should -Be 36500
        # Add-Content honours -WhatIf, so a dry run logs to the host only: assert on the host.
        # A declined manifest write (-WhatIf, or "no" under -Confirm) must veto the arming
        # itself, not merely ride on step 5's own ShouldProcess being declined too.
        $hostOut | Should -Match 'purge NOT armed: manifest not written'
        $hostOut | Should -Not -Match 'ARM purge'
    }

    It 'purge armee a une autre valeur : reparee puis rearmee, le journal ne parle pas de fuite' {
        $fx = New-ArchiverFixture -Cleanup 45
        # Step 1 logs before the script creates the archive directory; on a seat's very
        # first run its lines reach the host only. Pre-create it so the line is on file.
        New-Item -ItemType Directory -Path $fx.Archive -Force | Out-Null
        Invoke-Archiver -Fx $fx -PurgeDays 30 | Should -Be 0
        Get-Cleanup $fx | Should -Be 30
        $log = Get-Content -LiteralPath (Join-Path $fx.Archive 'archive.log') -Raw
        $log | Should -Match "REPAIR retention: cleanupPeriodDays 45 -> 36500 \(45 is not this run's -PurgeDays 30: another run's purge, or set by hand\)"
        $log | Should -Not -Match 'transcripts were being deleted'
    }

    It '-PurgeDays 0 (defaut) : comportement historique, 30 repare a 36500, purge off' {
        $fx = New-ArchiverFixture -Cleanup 30
        Invoke-Archiver -Fx $fx -PurgeDays 0 | Should -Be 0
        Get-Cleanup $fx | Should -Be 36500
        (Get-Manifest $fx).purge | Should -Be 'off'
        (Get-Manifest $fx).retention | Should -Be 'repaired-from-30'
    }
}
