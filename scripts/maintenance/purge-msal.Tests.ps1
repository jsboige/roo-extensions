# Pester tests for purge-msal.ps1 / purge-msal-cache.py / install-msal-purge-watch.ps1
# Issue #1422 point 3 — the purge fires unattended, so its guard is the only thing
# standing between a controlled write and a locked VS Code database. Every assertion
# below runs on a THROWAWAY sqlite fixture: the real state.vscdb is never opened.
#
# Guarded regressions:
#   1. -Apply with a live process of the same name REFUSES and writes nothing;
#   2. a dry-run leaves the database byte-identical (hash before/after);
#   3. --apply removes ONLY the pca:* target and leaves every other secret:// key;
#   4. a second --apply is a no-op ([DEJA-FAIT], exit 0) — the task may fire twice;
#   5. the installer's -DryRun registers no task.
#
# Run:  pwsh -File scripts/testing/run-pester-tests.ps1 -Path scripts/maintenance/purge-msal.Tests.ps1

BeforeAll {
    $script:here   = $PSScriptRoot
    $script:runner = Join-Path $PSScriptRoot 'purge-msal.ps1'
    $script:py     = Join-Path $PSScriptRoot 'purge-msal-cache.py'
    $script:inst   = Join-Path $PSScriptRoot 'install-msal-purge-watch.ps1'
    $script:tmp    = Join-Path ([IO.Path]::GetTempPath()) ('msalpurge-test-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $script:tmp -Force | Out-Null

    # A process guaranteed alive: the test host itself. Using its real name means the
    # guard is exercised for real, not mocked.
    $script:selfProc = (Get-Process -Id $PID).ProcessName

    function New-FixtureDb([string]$name) {
        $db = Join-Path $script:tmp $name
        $pyCode = @'
import sqlite3, sys
db = sys.argv[1]
con = sqlite3.connect(db)
con.execute("CREATE TABLE ItemTable (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB)")
rows = [
    'secret://{"extensionId":"vscode.microsoft-authentication","key":"pca:dead-refresh-token"}',
    'secret://{"extensionId":"vscode.microsoft-authentication","key":"other-account"}',
    'secret://{"extensionId":"vscode.github-authentication","key":"token-a"}',
    'secret://{"extensionId":"vscode.github-authentication","key":"token-b"}',
    'workbench.someSetting',
]
con.executemany("INSERT INTO ItemTable (key, value) VALUES (?, ?)", [(r, b"x") for r in rows])
con.commit(); con.close()
'@
        $pyFile = Join-Path $script:tmp 'mkfix.py'
        [System.IO.File]::WriteAllText($pyFile, $pyCode, (New-Object System.Text.UTF8Encoding($false)))
        & python $pyFile $db
        if ($LASTEXITCODE -ne 0) { throw "fixture creation failed" }
        return $db
    }

    function Get-Sha([string]$p) { (Get-FileHash -Path $p -Algorithm SHA256).Hash }

    # Probe run as a FILE, never inline: `powershell.exe -File` drops empty args, and a
    # double-quoted -c payload with nested quotes splits at the first \" under PS 5.1.
    $script:probePy = Join-Path $script:tmp 'probe.py'
    [System.IO.File]::WriteAllText($script:probePy, @'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
print(con.execute("SELECT COUNT(*) FROM ItemTable WHERE key LIKE 'secret://%'").fetchone()[0])
print(con.execute("SELECT COUNT(*) FROM ItemTable WHERE key LIKE '%pca:%'").fetchone()[0])
con.close()
'@, (New-Object System.Text.UTF8Encoding($false)))

    function Get-KeyCounts([string]$db) { @(& python $script:probePy $db) }
}

AfterAll {
    if (Test-Path $script:tmp) { Remove-Item -Recurse -Force $script:tmp }
}

Describe 'purge-msal.ps1 — la garde est la seule protection du mode sans surveillance' {

    It 'refuse -Apply quand un processus du nom surveille vit, et n ecrit rien' {
        $db = New-FixtureDb "guard-$([guid]::NewGuid().ToString('N')).vscdb"
        $before = Get-Sha $db
        $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script:runner `
            -StateDb $db -ProcessName $script:selfProc -Apply -LogFile (Join-Path $script:tmp 'guard.log') 2>&1 | Out-String
        $LASTEXITCODE | Should -Be 1
        $out | Should -Match '\[REFUS\]'
        (Get-Sha $db) | Should -Be $before
        # `.bak` ne doit pas exister : aucune sauvegarde n'est creee par un refus.
        @(Get-ChildItem -Path $script:tmp -Filter '*.bak-msalpurge-*' -ErrorAction SilentlyContinue).Count | Should -Be 0
    }

    It 'dry-run est pur : base identique octet pour octet' {
        $db = New-FixtureDb "dry-$([guid]::NewGuid().ToString('N')).vscdb"
        $before = Get-Sha $db
        $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script:runner `
            -StateDb $db -ProcessName 'NoSuchProc-1422' -LogFile (Join-Path $script:tmp 'dry.log') 2>&1 | Out-String
        $LASTEXITCODE | Should -Be 0
        $out | Should -Match 'cles cible pca:\*\s+= 1'
        $out | Should -Match 'autres cles secret://\s+= 3'
        $out | Should -Match '\[DRY-RUN\]'
        (Get-Sha $db) | Should -Be $before
    }
}

Describe 'purge-msal-cache.py — la purge est chirurgicale et idempotente' {

    It 'supprime uniquement la cle pca:* et laisse les autres secret:// intactes' {
        $db = New-FixtureDb "apply-$([guid]::NewGuid().ToString('N')).vscdb"
        $out = & python $script:py $db --apply 2>&1 | Out-String
        $LASTEXITCODE | Should -Be 0
        $out | Should -Match '\[PURGE\]\s+1 entree\(s\) supprimee\(s\), reste cible = 0'
        $out | Should -Match '\[VERIF\]\s+autres cles secret://\s+= 3 \(doit egaler 3\)'

        $probe = Get-KeyCounts $db
        $probe[0] | Should -Be '3'
        $probe[1] | Should -Be '0'

        @(Get-ChildItem -Path $script:tmp -Filter '*.bak-msalpurge-*' -ErrorAction SilentlyContinue).Count | Should -BeGreaterThan 0
    }

    It 'une seconde passe est un no-op explicite (la tache peut tirer deux fois)' {
        $db = New-FixtureDb "idem-$([guid]::NewGuid().ToString('N')).vscdb"
        & python $script:py $db --apply | Out-Null
        $LASTEXITCODE | Should -Be 0
        $out = & python $script:py $db --apply 2>&1 | Out-String
        $LASTEXITCODE | Should -Be 0
        $out | Should -Match '\[DEJA-FAIT\]'
    }
}

Describe 'install-msal-purge-watch.ps1 -DryRun — construit sans enregistrer' {

    It 'affiche la tache et ne cree aucune tache' {
        $name = 'MsalPurgeDryRun-' + [guid]::NewGuid().ToString('N')
        $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script:inst -DryRun -TaskName $name 2>&1 | Out-String
        # Un exit non nul doit dire POURQUOI dans le log du runner : sans cette ligne,
        # marshall-scripts-pester ne montrait que le code de sortie (mesure 13/11).
        if ($LASTEXITCODE -ne 0) { Write-Host "[SORTIE INSTALLATEUR]`n$out" }
        $LASTEXITCODE | Should -Be 0
        $out | Should -Match '\[DRY-RUN\] tache construite, RIEN enregistre'
        $out | Should -Match '-Watch'
        { Get-ScheduledTask -TaskName $name -ErrorAction Stop } | Should -Throw
    }
}
Describe 'install-msal-purge-watch.ps1 — aucune console (campagne anti-flash 03/12)' {

    # Pourquoi ces temoins : la tache affichait une fenetre ~100 ms a chaque sonde.
    # -WindowStyle Hidden n'est applique qu'APRES que PowerShell ait alloue et montre
    # sa console ; seul un lanceur .vbs (Run(cmd, 0, True) -> SW_HIDE dans le
    # STARTUPINFO du CreateProcess) n'en cree jamais. Un retour a
    # New-ScheduledTaskAction -Execute 'powershell.exe' doit casser CE fichier.

    It 'la tache construite pointe sur wscript.exe et un lanceur .vbs' {
        $name = 'MsalPurgeDryRun-' + [guid]::NewGuid().ToString('N')
        $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script:inst -DryRun -TaskName $name 2>&1 | Out-String
        if ($LASTEXITCODE -ne 0) { Write-Host "[SORTIE INSTALLATEUR]`n$out" }
        $LASTEXITCODE | Should -Be 0
        $out | Should -Match 'Execute\s+: wscript\.exe'
        $out | Should -Match '//B //Nologo'
        $out | Should -Match '\.vbs'
        # Le contenu du lanceur est construit (donc l'helper est bien charge), mais
        # rien n'est ecrit sur disque en dry-run.
        $out | Should -Match 'NON ecrit en dry-run'
        $out | Should -Not -Match 'Execute\s+: powershell\.exe'
        # La ligne de commande REELLEMENT construite ne porte plus -WindowStyle Hidden
        # (le mecanisme du flash). Mesuree dans la sortie, pas grepée dans le source :
        # un grep attrape aussi la prose qui explique pourquoi il a disparu.
        $cmdLine = @($out -split "`r?`n" | Where-Object { $_ -match 'Commande\s+:' })
        $cmdLine.Count | Should -Be 1
        ($cmdLine -join ' ') | Should -Not -Match 'WindowStyle'
    }

    It 'le source ne revient pas a une action powershell.exe directe (mutant)' {
        # Lecture AST, pas grep : un commentaire qui cite l'ancienne ligne ne doit ni
        # faire echouer le temoin ni le faire passer. Un retour du defaut se lit dans
        # les CommandAst, ou le commentaire n'existe pas.
        $parseErrors = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseFile($script:inst, [ref]$null, [ref]$parseErrors)
        $parseErrors.Count | Should -Be 0
        $calls = @($ast.FindAll({
            param($n)
            $n -is [System.Management.Automation.Language.CommandAst] -and
            $n.GetCommandName() -in @('New-ScheduledTaskAction', 'New-HardenLauncherVbs')
        }, $true))
        $newAction = @($calls | Where-Object { $_.GetCommandName() -eq 'New-ScheduledTaskAction' })
        # Une seule action enregistree, et c'est le lanceur sans console.
        $newAction.Count | Should -Be 1
        $newAction[0].Extent.Text | Should -Match 'wscript\.exe'
        $newAction[0].Extent.Text | Should -Not -Match 'powershell\.exe'
        # Le contenu du .vbs vient de l'helper teste du depot, jamais d'un litteral inline.
        @($calls | Where-Object { $_.GetCommandName() -eq 'New-HardenLauncherVbs' }).Count |
            Should -BeGreaterThan 0
    }

    It 'le lanceur .vbs porte la garde de propagation d erreur (echec visible)' {
        . (Join-Path $PSScriptRoot '..\scheduling\harden-hidden-tasks.lib.ps1')
        $vbs = New-HardenLauncherVbs -TaskName 'MsalPurgeGuard' -Execute 'powershell.exe' -Arguments '-NoProfile -File "C:\x y\purge-msal.ps1" -Watch'
        $vbs | Should -Match 'On Error Resume Next'
        $vbs | Should -Match 'WScript\.Quit Err\.Number'
        $vbs | Should -Match ', 0, True\)'
        # La ligne de commande du lanceur traverse le doublement de guillemets VBScript.
        $vbs | Should -Match '-Watch'
        $vbs | Should -Match ([regex]::Escape('C:\x y\purge-msal.ps1'))
    }

    It '-Uninstall retire le lanceur de la tache, meme si la tache a deja disparu' {
        # Pas d'enregistrement de tache ici : seul le nettoyage du lanceur est mesure.
        $name = 'MsalPurgeUninstall-' + [guid]::NewGuid().ToString('N')
        $dir = Join-Path $TestDrive 'launchers'
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        $vbs = Join-Path $dir "$name.vbs"
        [System.IO.File]::WriteAllText($vbs, "' fixture", (New-Object System.Text.UTF8Encoding($false)))

        $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script:inst -Uninstall -TaskName $name -LauncherDir $dir 2>&1 | Out-String
        if ($LASTEXITCODE -ne 0) { Write-Host "[SORTIE DESINSTALLATEUR]`n$out" }
        $LASTEXITCODE | Should -Be 0
        $out | Should -Match 'absente : rien a retirer'
        $out | Should -Match 'lanceur retire'
        Test-Path $vbs | Should -BeFalse
    }
}
