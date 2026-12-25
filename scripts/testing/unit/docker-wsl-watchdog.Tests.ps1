# Pester 5 tests for the Docker/WSL watchdog bench (#5719).
#
# On 23/12 at 13:42Z a Maintenance bench ran a copy of a script that cuts WSL and
# Docker; the copy had kept the real commands and the VM of ai-01 went down for
# four minutes (4th incident of the family since 13/12). The same hole was here:
# scripts/windows/test-docker-watchdog.ps1 runs the REAL watchdog on a fake Docker
# log, and the watchdog had no way to name an action without doing it. From an
# elevated shell, `docker-hang` stops com.docker.service, and `wsl-switch-lost`
# restarts hns then runs `wsl --shutdown`.
#
# Fix under test: the watchdog takes -DryRun (its three action functions log
# DRYRUN and return before their cutting command) and the bench always passes it.
#
# Layers:
#   - static (every platform, unit-pester on ubuntu): the parameter, one guard
#     before every cutting command of each action function, no cutting command
#     outside them, the bench passing -DryRun -- and a mutation that removes any
#     of those is caught.
#   - behavioural (Windows only): the watchdog runs as a powershell.exe 5.1 child
#     whose cutting commands are shadowed by functions that only record their
#     call. Under -DryRun the record stays empty; the control run WITHOUT -DryRun
#     records the real attempts, so the instrument is shown to see them.

BeforeAll {
    $script:wdPath = Join-Path $PSScriptRoot '../../windows/docker-wsl-watchdog.ps1'
    $script:benchPath = Join-Path $PSScriptRoot '../../windows/test-docker-watchdog.ps1'

    $tokens = $null
    $script:wdErrors = $null
    $script:wdText = Get-Content -Raw -LiteralPath $script:wdPath
    $script:wdAst = [System.Management.Automation.Language.Parser]::ParseInput(
        $script:wdText, [ref]$tokens, [ref]$script:wdErrors)

    function Get-FunctionAst($Ast, [string]$Name) {
        $found = @($Ast.FindAll({
            param($n)
            $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $Name
        }, $true))
        if ($found.Count -eq 0) { return $null }
        $found[0]
    }

    # A command that stops or restarts the Docker service, restarts hns, or asks
    # wsl for --shutdown.
    function Test-IsCutCommand($Node) {
        if ($Node -isnot [System.Management.Automation.Language.CommandAst]) { return $false }
        $name = $Node.GetCommandName()
        if ($name -in @('Stop-Service', 'Start-Service', 'Restart-Service')) { return $true }
        if ($name -eq 'wsl') {
            return (@($Node.CommandElements | ForEach-Object { $_.Extent.Text }) -contains '--shutdown')
        }
        return $false
    }

    function Get-OwnerFunction($Node) {
        $p = $Node.Parent
        while ($p) {
            if ($p -is [System.Management.Automation.Language.FunctionDefinitionAst]) { return $p.Name }
            $p = $p.Parent
        }
        return ''
    }

    function Get-DryRunGuard($Fn) {
        $found = @($Fn.FindAll({
            param($n)
            $n -is [System.Management.Automation.Language.IfStatementAst] -and
                $n.Clauses[0].Item1.Extent.Text -match '\$DryRun'
        }, $true))
        if ($found.Count -eq 0) { return $null }
        $found[0]
    }

    # True when the function holds exactly one `if ($DryRun) {...}`, at least one
    # cutting command, and every cutting command stands after that guard.
    function Test-DryRunGuardsTheCut($Fn) {
        if (-not $Fn) { return $false }
        $guards = @($Fn.FindAll({
            param($n)
            $n -is [System.Management.Automation.Language.IfStatementAst] -and
                $n.Clauses[0].Item1.Extent.Text -match '\$DryRun'
        }, $true))
        if ($guards.Count -ne 1) { return $false }
        $guardEnd = $guards[0].Extent.EndOffset
        $cuts = @($Fn.FindAll({ param($n) Test-IsCutCommand $n }, $true))
        if ($cuts.Count -lt 1) { return $false }
        return (@($cuts | Where-Object { $_.Extent.StartOffset -lt $guardEnd }).Count -eq 0)
    }

    # The same function text with its `if ($DryRun) {...}` block removed.
    function Remove-DryRunGuard($Fn) {
        $guard = Get-DryRunGuard $Fn
        if (-not $guard) { return $null }
        $text = $Fn.Extent.Text
        $start = $guard.Extent.StartOffset - $Fn.Extent.StartOffset
        $text.Remove($start, $guard.Extent.EndOffset - $guard.Extent.StartOffset)
    }

    # The bench's single call: `& $scriptPath ...`.
    function Get-BenchCall([string]$Text) {
        $t = $null; $e = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseInput($Text, [ref]$t, [ref]$e)
        $found = @($ast.FindAll({
            param($n)
            $n -is [System.Management.Automation.Language.CommandAst] -and
                $n.InvocationOperator -eq [System.Management.Automation.Language.TokenKind]::Ampersand -and
                $n.CommandElements.Count -gt 0 -and
                $n.CommandElements[0].Extent.Text -eq '$scriptPath'
        }, $true))
        if ($found.Count -eq 0) { return $null }
        $found[0]
    }

    function Test-CallPassesDryRun($Call) {
        if (-not $Call) { return $false }
        return (@($Call.CommandElements | Where-Object {
            $_ -is [System.Management.Automation.Language.CommandParameterAst] -and
                $_.ParameterName -eq 'DryRun'
        }).Count -eq 1)
    }
}

Describe 'docker-wsl-watchdog.ps1 - static contract (all platforms)' {
    It 'parses without error' {
        @($script:wdErrors).Count | Should -Be 0
    }

    It 'exposes a DryRun switch' {
        $dryRun = @($script:wdAst.ParamBlock.Parameters | Where-Object { $_.Name.VariablePath.UserPath -eq 'DryRun' })
        $dryRun.Count | Should -Be 1
        $dryRun[0].StaticType.FullName | Should -Be 'System.Management.Automation.SwitchParameter'
    }

    It 'Restart-DockerService: one guard stands before Stop-Service / Start-Service' {
        Test-DryRunGuardsTheCut (Get-FunctionAst $script:wdAst 'Restart-DockerService') | Should -BeTrue
    }

    It 'Restart-HNSService: one guard stands before Restart-Service' {
        Test-DryRunGuardsTheCut (Get-FunctionAst $script:wdAst 'Restart-HNSService') | Should -BeTrue
    }

    It 'Attempt-WSLShutdown: one guard stands before wsl --shutdown' {
        Test-DryRunGuardsTheCut (Get-FunctionAst $script:wdAst 'Attempt-WSLShutdown') | Should -BeTrue
    }

    It 'counter-proof: a function whose guard is removed is caught' {
        foreach ($name in @('Restart-DockerService', 'Restart-HNSService', 'Attempt-WSLShutdown')) {
            $mutated = Remove-DryRunGuard (Get-FunctionAst $script:wdAst $name)
            $mutated | Should -Not -BeNullOrEmpty -Because "$name holds no guard to remove"
            Test-DryRunGuardsTheCut (Get-FunctionAst ([System.Management.Automation.Language.Parser]::ParseInput($mutated, [ref]$null, [ref]$null)) $name) |
                Should -BeFalse -Because "$name without its guard must fail the check"
        }
    }

    It 'counter-proof: a second guard in the same function is caught' {
        $fn = Get-FunctionAst $script:wdAst 'Attempt-WSLShutdown'
        $twice = [regex]::Replace($fn.Extent.Text, [regex]::Escape('if ($DryRun) {'), "if (`$DryRun) { if (`$DryRun) { }", 1)
        $twice | Should -Not -Be $fn.Extent.Text
        Test-DryRunGuardsTheCut (Get-FunctionAst ([System.Management.Automation.Language.Parser]::ParseInput($twice, [ref]$null, [ref]$null)) 'Attempt-WSLShutdown') |
            Should -BeFalse
    }

    It 'no cutting command stands outside the three guarded functions' {
        $guarded = @('Restart-DockerService', 'Restart-HNSService', 'Attempt-WSLShutdown')
        $outside = @($script:wdAst.FindAll({ param($n) Test-IsCutCommand $n }, $true) |
            Where-Object { (Get-OwnerFunction $_) -notin $guarded })
        $outside.Count | Should -Be 0 -Because 'a cut outside a guarded function would run from the bench'
    }
}

Describe 'test-docker-watchdog.ps1 - the bench passes -DryRun (all platforms)' {
    It 'the one call to the watchdog carries -DryRun' {
        $benchText = Get-Content -Raw -LiteralPath $script:benchPath
        Test-CallPassesDryRun (Get-BenchCall $benchText) | Should -BeTrue
    }

    It 'counter-proof: the same call without -DryRun is caught' {
        $benchText = Get-Content -Raw -LiteralPath $script:benchPath
        $mutated = $benchText.Replace('-LogPath $testLogPath -DryRun -Verbose', '-LogPath $testLogPath -Verbose')
        $mutated | Should -Not -Be $benchText -Because 'the bench no longer spells the call this way: update the mutation'
        Test-CallPassesDryRun (Get-BenchCall $mutated) | Should -BeFalse
    }

    It 'the check made by the installer carries -DryRun too' {
        $setup = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot '../../windows/setup-docker-watchdog.ps1')
        Test-CallPassesDryRun (Get-BenchCall $setup) | Should -BeTrue
    }
}

Describe 'docker-wsl-watchdog.ps1 - behaviour (Windows, child process with shadowed cuts)' {
    $onWindows = ($env:OS -eq 'Windows_NT')

    BeforeAll {
        # Every command of the watchdog that could cut the host is replaced by a
        # function that records its call and does nothing else. A simple function
        # (no param block) receives every argument in $args, -ErrorAction included.
        $script:harness = @'
param([string]$Watchdog, [string]$Out, [string]$WorkDir, [switch]$DryRun)
$global:rec = New-Object System.Collections.ArrayList
function Record([string]$Line) { [void]$global:rec.Add($Line) }
function Stop-Service { Record ('Stop-Service ' + ($args -join ' ')) }
function Start-Service { Record ('Start-Service ' + ($args -join ' ')) }
function Restart-Service { Record ('Restart-Service ' + ($args -join ' ')) }
function Start-Sleep { }
function wsl { Record ('wsl ' + ($args -join ' ')) }
function docker { Record ('docker ' + ($args -join ' ')); '24.0.0' }
function Get-VMSwitch { $null }
function Get-NetAdapter { $null }
$fake = Join-Path $WorkDir 'monitor.log'
$line = '2026-04-14 10:00:00 [main.enginedependencies] still waiting for init control API to respond after 0 h 6 m'
[System.IO.File]::WriteAllText($fake, $line + "`r`n")
$log = Join-Path (Join-Path $WorkDir 'wd') 'watchdog.log'
if ($DryRun) { & $Watchdog -LogPath $fake -WatchdogLogPath $log -DryRun }
else { & $Watchdog -LogPath $fake -WatchdogLogPath $log }
[System.IO.File]::WriteAllLines($Out, [string[]]$global:rec, (New-Object System.Text.UTF8Encoding($false)))
'@
        $script:runWatchdog = {
            param([string]$Tag, [switch]$DryRun)
            $work = Join-Path ([IO.Path]::GetTempPath()) ("wd-$Tag-{0}-{1}" -f $PID, [Guid]::NewGuid().ToString('N').Substring(0, 8))
            New-Item -ItemType Directory -Path $work -Force | Out-Null
            try {
                $harness = Join-Path $work 'harness.ps1'
                [IO.File]::WriteAllText($harness, $script:harness, (New-Object System.Text.UTF8Encoding($false)))
                $record = Join-Path $work 'record.txt'
                $child = Join-Path $work 'child.txt'
                $watchdog = (Resolve-Path -LiteralPath $script:wdPath).Path
                if ($DryRun) {
                    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $harness -Watchdog $watchdog -Out $record -WorkDir $work -DryRun 2>&1 |
                        Out-File -FilePath $child -Encoding UTF8
                } else {
                    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $harness -Watchdog $watchdog -Out $record -WorkDir $work 2>&1 |
                        Out-File -FilePath $child -Encoding UTF8
                }
                [pscustomobject]@{
                    Exit     = $LASTEXITCODE
                    Child    = Get-Content -Raw -LiteralPath $child
                    Calls    = @([IO.File]::ReadAllLines($record) | ForEach-Object { $_.Trim() } | Where-Object { $_ })
                    Log      = Get-Content -Raw -LiteralPath (Join-Path (Join-Path $work 'wd') 'watchdog.log')
                }
            } finally {
                Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
    }

    It 'under -DryRun no cutting command is reached, and each one is logged DRYRUN' -Skip:(-not $onWindows) {
        $run = & $script:runWatchdog -Tag 'dry' -DryRun
        $run.Exit | Should -Be 0 -Because $run.Child
        $run.Calls.Count | Should -Be 0 -Because ('cutting commands reached under -DryRun: ' + ($run.Calls -join ' ; '))
        $run.Log | Should -Match 'DRYRUN: Stop-Service/Start-Service com\.docker\.service'
        $run.Log | Should -Match 'DRYRUN: Restart-Service hns'
        $run.Log | Should -Match 'DRYRUN: wsl --shutdown'
        $run.Log | Should -Not -Match 'Stopping com\.docker\.service|WSL shutdown command executed'
        # The summary must not claim an action that a dry run did not take.
        $run.Log | Should -Match 'DRYRUN: nothing was done, no alert sent'
        $run.Log | Should -Not -MatchExactly 'ACTION TAKEN|ALERT SENT'
    }

    It 'control: WITHOUT -DryRun the same run reaches every cutting command (the instrument sees them)' -Skip:(-not $onWindows) {
        $run = & $script:runWatchdog -Tag 'ctl'
        $run.Exit | Should -Be 0 -Because $run.Child
        $run.Calls | Should -Contain 'Stop-Service -Name com.docker.service -Force -ErrorAction Stop'
        $run.Calls | Should -Contain 'Start-Service -Name com.docker.service -ErrorAction Stop'
        $run.Calls | Should -Contain 'Restart-Service -Name hns -Force -ErrorAction Stop'
        $run.Calls | Should -Contain 'wsl --shutdown'
        $run.Log | Should -Match 'ACTION TAKEN: Docker service restarted'
    }
}
