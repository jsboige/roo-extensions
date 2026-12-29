# Pester 5 tests for the SCRIPT-TARGET audit of harden-hidden-tasks (constat #5933).
#
# Measured defect (po-2028, 28-29/12/2026): the -DryRun reported two healthy ACTIVE tasks as
# `stale-target (introuvable)` and exited 1. Both launchers pass a DATA path as an argument
# (`-StatePath ...\console-windows.json`, `--out ...\last-run.json`). The pattern
# `[^"'\r\n]*?\.(?:ps1|py|js|cjs|bat|cmd|exe)` is lazy and had NO boundary after the
# extension: the capture stopped at `.js` inside `.json`, Test-Path failed on the truncated
# path, and a healthy launcher made the audit red. Same family: `.pyc` read as `.py`,
# `.js.map` read as `.js`.
#
# These tests are pure: the function lives in harden-hidden-tasks.lib.ps1 and takes the
# launcher TEXT as a parameter. No scheduled task is read or registered, no filesystem is
# touched -- the suite runs on the CI ubuntu runner (unit-pester job) as well as on a
# Windows seat.
BeforeAll {
    $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
    . (Join-Path $projectRoot "scripts/scheduling/harden-hidden-tasks.lib.ps1")
    $script:mainPath = Join-Path $projectRoot "scripts/scheduling/harden-hidden-tasks.ps1"
    $script:mainText = Get-Content $script:mainPath -Raw
    # The exact shape a hardened launcher freezes: the command line, quotes doubled for
    # VBScript, carrying a DATA argument whose name starts with a script extension.
    $script:consoleWindowsLine = 'rc = sh.Run("""C:\WINDOWS\System32\WindowsPowerShell\v1.0\powershell.exe"" -NoProfile -ExecutionPolicy Bypass -File ""C:\ProgramData\maint-scripts\guard_console_windows.ps1"" -Apply -StatePath ""C:\ProgramData\maint-scripts\state\console-windows.json"" -LogPath ""C:\ProgramData\maint-scripts\logs\console-windows.log""", 0, True)'
    $script:pgE2eLine = 'rc = sh.Run("""C:\Users\seat\miniconda3\envs\mcp-jupyter\pythonw.exe"" -X utf8 ""D:\dev\roo-extensions\scripts\scheduling\run-pg-e2e-check.py"" --image ""pgvector/pgvector:pg16"" --out ""C:\Users\seat\.roo-state-manager\pg-e2e\last-run.json""", 0, True)'
}

Describe "Get-LauncherScriptTarget (#5933)" {
    It "does not read a .json data argument as a .js script (Guard-Console-Windows shape)" {
        $targets = @(Get-LauncherScriptTarget -Text $script:consoleWindowsLine)
        $targets | Should -Contain 'C:\WINDOWS\System32\WindowsPowerShell\v1.0\powershell.exe'
        $targets | Should -Contain 'C:\ProgramData\maint-scripts\guard_console_windows.ps1'
        @($targets | Where-Object { $_ -like '*.js' }).Count | Should -Be 0
    }

    It "does not read a .json data argument as a .js script (roo-pg-e2e-check shape)" {
        $targets = @(Get-LauncherScriptTarget -Text $script:pgE2eLine)
        $targets | Should -Contain 'C:\Users\seat\miniconda3\envs\mcp-jupyter\pythonw.exe'
        $targets | Should -Contain 'D:\dev\roo-extensions\scripts\scheduling\run-pg-e2e-check.py'
        @($targets | Where-Object { $_ -like '*.js' }).Count | Should -Be 0
    }

    It "an unquoted .json between blanks is not a script either" {
        @(Get-LauncherScriptTarget -Text '-File D:\maint\x.ps1 --out D:\store\last-run.json --image img').Count | Should -Be 1
    }

    It "a compiled .pyc is not read as a .py target" {
        @(Get-LauncherScriptTarget -Text '-File D:\maint\mod.pyc').Count | Should -Be 0
    }

    It "a source map .js.map is not read as a .js target" {
        @(Get-LauncherScriptTarget -Text 'wscript //E:jscript D:\maint\app.js.map').Count | Should -Be 0
    }

    It "a sibling backup .ps1.bak is not read as the .ps1 target" {
        @(Get-LauncherScriptTarget -Text '-File D:\maint\rotate.ps1.bak').Count | Should -Be 0
    }

    It "an .exe followed by a config suffix is not read as the executable" {
        @(Get-LauncherScriptTarget -Text '-File D:\maint\tool.exe.config').Count | Should -Be 0
    }

    It "a REAL .js target is still read, whole" {
        $targets = @(Get-LauncherScriptTarget -Text 'rc = sh.Run("""C:\WINDOWS\System32\wscript.exe"" //E:jscript ""D:\maint\host.js""", 0, True)')
        $targets | Should -Contain 'D:\maint\host.js'
    }

    It "a target followed by a VBScript-doubled quote is still read" {
        $targets = @(Get-LauncherScriptTarget -Text 'rc = sh.Run("""C:\Program Files\PowerShell\7\pwsh.exe"" -File ""D:\maint\rotate.ps1""", 0, True)')
        $targets | Should -Contain 'D:\maint\rotate.ps1'
    }

    It "a target followed by a blank or by the end of the text is still read" {
        @(Get-LauncherScriptTarget -Text 'pwsh -File D:\maint\rotate.ps1 -DryRun') | Should -Contain 'D:\maint\rotate.ps1'
        @(Get-LauncherScriptTarget -Text 'pwsh -File D:\maint\rotate.ps1') | Should -Contain 'D:\maint\rotate.ps1'
    }

    It "a target closed by a sentence period is still read" {
        @(Get-LauncherScriptTarget -Text "' cible : D:\maint\rotate.ps1.") | Should -Contain 'D:\maint\rotate.ps1'
    }

    It "a .json lying further right does not hide the real script target left of it" {
        $targets = @(Get-LauncherScriptTarget -Text '-File D:\maint\collect.ps1 -Out D:\store\report.json')
        $targets.Count | Should -Be 1
        $targets[0] | Should -Be 'D:\maint\collect.ps1'
    }

    It "keeps the path as written (backslashes, case) and trims edge blanks" {
        $t = @(Get-LauncherScriptTarget -Text '  D:\Maint\Run.PS1  ')
        $t.Count | Should -Be 1
        $t[0] | Should -Be 'D:\Maint\Run.PS1'
    }

    It "returns nothing for empty or whitespace input" {
        @(Get-LauncherScriptTarget -Text '').Count | Should -Be 0
        @(Get-LauncherScriptTarget -Text '   ').Count | Should -Be 0
    }
}

Describe "harden-hidden-tasks.ps1 wiring (#5933)" {
    It "reads the launcher targets through Get-LauncherScriptTarget" {
        $script:mainText | Should -Match 'Get-LauncherScriptTarget -Text \$vbsText'
    }

    It "no longer carries a second, boundary-less copy of the target pattern" {
        $script:mainText | Should -Not -Match '\$targetPattern'
        $script:mainText | Should -Not -Match 'Matches\(\$vbsText, \$targetPattern\)'
    }
}
