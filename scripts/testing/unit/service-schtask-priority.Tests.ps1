# service-schtask-priority.Tests.ps1
#
# Guard: a scheduled task that starts a service asks for a priority that reads
# the disk at normal speed.
#
# Why (measured on myia-ai-01, 2026-12-22): Task Scheduler gives priority 7 to a
# task that asks for nothing. At 7 the process and every child it starts read
# the disk at LOW I/O priority, and "start /normal" does not lift it. mcp-proxy
# starts in 2 to 11 s at normal I/O priority and never within 45 s at low I/O
# priority while other programs use the disk (5 runs out of 5): the port stayed
# closed for minutes and the MCP tools of the seats timed out.
#
# Scope, on purpose: only the installers of tasks that start a service kept for
# days, or that probe that service the way a session would. Cleanups, backups,
# publishers and workers must keep the default: yielding the disk is right for
# them. A new installer of a service is added to the list below by hand; this
# test does not find it.
#
# The installers are not executed: the ubuntu unit-pester runner has no
# ScheduledTasks module. The check reads their syntax tree, so a "-Priority" in
# a comment or in a string does not count.
#
# Run:  powershell -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/service-schtask-priority.Tests.ps1

BeforeDiscovery {
    $script:serviceInstallers = @(
        'scripts/mcp-watchdog/apply-phase2-principal.ps1'
        'scripts/infra/mcp-proxy-host/Install-RooStateManagerProxy.ps1'
        'scripts/deployment/install-sk-agent-daemon-schtask.ps1'
        'scripts/infra/install-docker-autostart.ps1'
        'scripts/mcp-watchdog/install-mcp-chain-healthcheck-schtask.ps1'
        'scripts/gdrivefs-watchdog/install-gdrivefs-watchdog-schtask.ps1'
    )
}

BeforeAll {
    $script:repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path

    # Returns one finding per New-ScheduledTaskSettingsSet that keeps the
    # default priority or asks for 7 or more (empty = the text holds the rule).
    function Get-ServicePriorityFindings {
        param([string]$Text)

        $errors = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseInput($Text, [ref]$null, [ref]$errors)
        if ($errors) { return @("the script does not parse: $($errors[0].Message)") }

        $calls = @($ast.FindAll({
                    param($node)
                    $node -is [System.Management.Automation.Language.CommandAst] -and
                    $node.GetCommandName() -eq 'New-ScheduledTaskSettingsSet'
                }, $true))
        if ($calls.Count -eq 0) { return @('no call to New-ScheduledTaskSettingsSet: this test no longer reads what registers the task') }

        foreach ($call in $calls) {
            $value = $null
            for ($i = 0; $i -lt $call.CommandElements.Count; $i++) {
                $element = $call.CommandElements[$i]
                if ($element -isnot [System.Management.Automation.Language.CommandParameterAst]) { continue }
                if ($element.ParameterName -ne 'Priority') { continue }
                $value = if ($element.Argument) { $element.Argument.Extent.Text }
                elseif ($i + 1 -lt $call.CommandElements.Count) { $call.CommandElements[$i + 1].Extent.Text }
            }
            if ($null -eq $value) { "line $($call.Extent.StartLineNumber): no -Priority, so the task gets 7 and its service reads the disk at low priority" }
            elseif ($value -notmatch '^[0-6]$') { "line $($call.Extent.StartLineNumber): -Priority $value is not a number from 0 to 6" }
        }
    }
}

Describe 'Service installers - the task asks for a normal disk priority' {
    It '<_>' -ForEach $script:serviceInstallers {
        $text = [System.IO.File]::ReadAllText((Join-Path $script:repoRoot $_))
        (Get-ServicePriorityFindings -Text $text) -join "`n" | Should -BeNullOrEmpty
    }

    It 'MUTANT <_>: without its -Priority the installer is reported' -ForEach $script:serviceInstallers {
        $text = [System.IO.File]::ReadAllText((Join-Path $script:repoRoot $_))
        $mutant = $text -replace '-Priority 4', ''
        $mutant | Should -Not -BeExactly $text
        (Get-ServicePriorityFindings -Text $mutant) -join "`n" | Should -Match 'no -Priority'
    }
}

Describe 'Service installers - the check itself' {
    It 'reports the default priority written out loud' {
        Get-ServicePriorityFindings -Text '$s = New-ScheduledTaskSettingsSet -Priority 7' | Should -Match 'is not a number from 0 to 6'
    }

    It 'does not take a -Priority written in a comment or a string for the real one' {
        $text = "# -Priority 4`n`$note = '-Priority 4'`n`$s = New-ScheduledTaskSettingsSet -StartWhenAvailable"
        Get-ServicePriorityFindings -Text $text | Should -Match 'no -Priority'
    }

    It 'reads every call: a second one at the default is reported' {
        $text = "`$a = New-ScheduledTaskSettingsSet -Priority 4`n`$b = New-ScheduledTaskSettingsSet -StartWhenAvailable"
        @(Get-ServicePriorityFindings -Text $text).Count | Should -Be 1
    }

    It 'is not mute on a file that registers no task' {
        Get-ServicePriorityFindings -Text 'Write-Output 1' | Should -Match 'no call to New-ScheduledTaskSettingsSet'
    }
}
