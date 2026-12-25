# Pester 5 tests for the robustness suite's service-stop scenario (#5719).
#
# The family of the 23/12 incident: a bench runs a host-stopping command on a
# production seat. This one is in this repository: Test-ServiceStopScenario picks
# the FIRST running automatic service of the seat and stops it (then restarts it),
# so a manual run of the robustness suite could take down a neighbour's service.
# Nothing calls the suite automatically (no scheduled task, no CI step, no doc);
# it is launched by hand with -RunAll / -FailureTest.
#
# Fix under test: the real stop/start happens only when -AllowServiceStop is
# given; without it the scenario names the candidate service and changes nothing.
#
# Layers:
#   - static (every platform, unit-pester on ubuntu): the parameter, one guard
#     before the service-stopping commands, no such command outside the guarded
#     function -- and a mutation that removes the guard is caught.
#   - behavioural (Windows only): the scenario, extracted from the script, runs
#     as a powershell.exe 5.1 child whose Stop-Service / Start-Service are
#     shadowed recorders. Without the flag nothing is recorded; with it, the
#     control run records the attempt -- so the instrument is shown to see it.

BeforeAll {
    $script:srcPath = Join-Path $PSScriptRoot '../../monitoring/robustness-tests.ps1'

    $tokens = $null
    $script:srcErrors = $null
    $script:srcText = Get-Content -Raw -LiteralPath $script:srcPath
    $script:srcAst = [System.Management.Automation.Language.Parser]::ParseInput(
        $script:srcText, [ref]$tokens, [ref]$script:srcErrors)

    function Get-FunctionAst($Ast, [string]$Name) {
        $found = @($Ast.FindAll({
            param($n)
            $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $Name
        }, $true))
        if ($found.Count -eq 0) { return $null }
        $found[0]
    }

    function Test-IsServiceStopCommand($Node) {
        if ($Node -isnot [System.Management.Automation.Language.CommandAst]) { return $false }
        return ($Node.GetCommandName() -in @('Stop-Service', 'Start-Service', 'Restart-Service'))
    }

    function Get-OwnerFunction($Node) {
        $p = $Node.Parent
        while ($p) {
            if ($p -is [System.Management.Automation.Language.FunctionDefinitionAst]) { return $p.Name }
            $p = $p.Parent
        }
        return ''
    }

    # Exactly one `if (-not $AllowServiceStop) {...}` and every service-stopping
    # command of the function stands after it.
    function Test-GuardGuardsTheStop($Fn) {
        if (-not $Fn) { return $false }
        $guards = @($Fn.FindAll({
            param($n)
            $n -is [System.Management.Automation.Language.IfStatementAst] -and
                $n.Clauses[0].Item1.Extent.Text -match '\$AllowServiceStop'
        }, $true))
        if ($guards.Count -ne 1) { return $false }
        $guardEnd = $guards[0].Extent.EndOffset
        $stops = @($Fn.FindAll({ param($n) Test-IsServiceStopCommand $n }, $true))
        if ($stops.Count -lt 1) { return $false }
        return (@($stops | Where-Object { $_.Extent.StartOffset -lt $guardEnd }).Count -eq 0)
    }

    function Remove-Guard($Fn) {
        $guard = @($Fn.FindAll({
            param($n)
            $n -is [System.Management.Automation.Language.IfStatementAst] -and
                $n.Clauses[0].Item1.Extent.Text -match '\$AllowServiceStop'
        }, $true))[0]
        if (-not $guard) { return $null }
        $text = $Fn.Extent.Text
        $start = $guard.Extent.StartOffset - $Fn.Extent.StartOffset
        $text.Remove($start, $guard.Extent.EndOffset - $guard.Extent.StartOffset)
    }
}

Describe 'robustness-tests.ps1 - the service-stop scenario is opt-in (all platforms)' {
    It 'parses without error' {
        @($script:srcErrors).Count | Should -Be 0
    }

    It 'exposes an AllowServiceStop switch' {
        $flag = @($script:srcAst.ParamBlock.Parameters | Where-Object { $_.Name.VariablePath.UserPath -eq 'AllowServiceStop' })
        $flag.Count | Should -Be 1
        $flag[0].StaticType.FullName | Should -Be 'System.Management.Automation.SwitchParameter'
    }

    It 'one guard stands before the service-stopping commands of Test-ServiceStopScenario' {
        Test-GuardGuardsTheStop (Get-FunctionAst $script:srcAst 'Test-ServiceStopScenario') | Should -BeTrue
    }

    It 'counter-proof: a scenario whose guard is removed is caught' {
        $mutated = Remove-Guard (Get-FunctionAst $script:srcAst 'Test-ServiceStopScenario')
        $mutated | Should -Not -BeNullOrEmpty
        Test-GuardGuardsTheStop (Get-FunctionAst ([System.Management.Automation.Language.Parser]::ParseInput($mutated, [ref]$null, [ref]$null)) 'Test-ServiceStopScenario') |
            Should -BeFalse
    }

    It 'counter-proof: a second guard in the same function is caught' {
        $fn = Get-FunctionAst $script:srcAst 'Test-ServiceStopScenario'
        $twice = [regex]::Replace($fn.Extent.Text, [regex]::Escape('if (-not $AllowServiceStop) {'), "if (-not `$AllowServiceStop) { if (-not `$AllowServiceStop) { }", 1)
        $twice | Should -Not -Be $fn.Extent.Text
        Test-GuardGuardsTheStop (Get-FunctionAst ([System.Management.Automation.Language.Parser]::ParseInput($twice, [ref]$null, [ref]$null)) 'Test-ServiceStopScenario') |
            Should -BeFalse
    }

    It 'no service-stopping command stands outside the guarded function' {
        $outside = @($script:srcAst.FindAll({ param($n) Test-IsServiceStopCommand $n }, $true) |
            Where-Object { (Get-OwnerFunction $_) -ne 'Test-ServiceStopScenario' })
        $outside.Count | Should -Be 0 -Because 'a service stopped outside the guarded function would run from the bench'
    }
}

Describe 'robustness-tests.ps1 - behaviour (Windows, child process with shadowed stops)' {
    $onWindows = ($env:OS -eq 'Windows_NT')

    BeforeAll {
        # Shadows first, then the scenario extracted from the script, then the call.
        # A simple function (no param block) receives every argument in $args.
        $script:shadows = @'
$global:rec = New-Object System.Collections.ArrayList
function Record([string]$Line) { [void]$global:rec.Add($Line) }
function Stop-Service { Record ('Stop-Service ' + ($args -join ' ')) }
function Start-Service { Record ('Start-Service ' + ($args -join ' ')) }
function Start-Sleep { }
'@
        $script:tail = @'
$result = Test-ServiceStopScenario
[System.IO.File]::WriteAllLines($Out, [string[]]$global:rec, (New-Object System.Text.UTF8Encoding($false)))
[System.IO.File]::WriteAllText($ResultOut, ($result | ConvertTo-Json -Depth 4))
'@
        $script:runScenario = {
            param([string]$Tag, [switch]$AllowServiceStop)
            $work = Join-Path ([IO.Path]::GetTempPath()) ("rob-$Tag-{0}-{1}" -f $PID, [Guid]::NewGuid().ToString('N').Substring(0, 8))
            New-Item -ItemType Directory -Path $work -Force | Out-Null
            try {
                $fn = Get-FunctionAst $script:srcAst 'Test-ServiceStopScenario'
                $child = Join-Path $work 'child.ps1'
                $head = "param([string]`$Out, [string]`$ResultOut, [switch]`$AllowServiceStop)`r`n"
                $text = $head + $script:shadows + "`r`n" + $fn.Extent.Text + "`r`n" + $script:tail
                [IO.File]::WriteAllText($child, $text, (New-Object System.Text.UTF8Encoding($false)))
                $record = Join-Path $work 'record.txt'
                $result = Join-Path $work 'result.json'
                if ($AllowServiceStop) {
                    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $child -Out $record -ResultOut $result -AllowServiceStop 2>&1 |
                        Out-File -FilePath (Join-Path $work 'child.txt') -Encoding UTF8
                } else {
                    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $child -Out $record -ResultOut $result 2>&1 |
                        Out-File -FilePath (Join-Path $work 'child.txt') -Encoding UTF8
                }
                [pscustomobject]@{
                    Exit   = $LASTEXITCODE
                    Child  = Get-Content -Raw -LiteralPath (Join-Path $work 'child.txt')
                    Calls  = @([IO.File]::ReadAllLines($record) | ForEach-Object { $_.Trim() } | Where-Object { $_ })
                    Result = (Get-Content -Raw -LiteralPath $result | ConvertFrom-Json)
                }
            } finally {
                Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
    }

    It 'without -AllowServiceStop no service is stopped, and the candidate is named' -Skip:(-not $onWindows) {
        $run = & $script:runScenario -Tag 'safe'
        $run.Exit | Should -Be 0 -Because $run.Child
        $run.Calls.Count | Should -Be 0 -Because ('a service-stopping command ran without the flag: ' + ($run.Calls -join ' ; '))
        $run.Result.Success | Should -BeTrue
        $run.Result.Message | Should -Match 'aucun service arrete'
    }

    It 'control: with -AllowServiceStop the scenario really attempts the stop (the instrument sees it)' -Skip:(-not $onWindows) {
        $run = & $script:runScenario -Tag 'ctl' -AllowServiceStop
        $run.Exit | Should -Be 0 -Because $run.Child
        $run.Calls.Count | Should -BeGreaterThan 0
        ($run.Calls | Where-Object { $_ -like 'Stop-Service *' }).Count | Should -Be 1
    }
}
