# Pester tests for the raw event log of a Worker iteration (#5646).
#
# Incident (5 runs on myia-ai-01, 29/11 -> 22/12): the stream loop of Invoke-Claude reopened
# worker-iter-*.log with Add-Content for every event. When another process held the file at that
# instant, the write threw under $ErrorActionPreference = "Stop", the stream stopped being read
# while the claude session went on to its normal end, and the run was reported as failed without
# its final message.
#
# The three helpers are the SHIPPED ones, loaded from the script by Import-WorkerFunctions.ps1.
#
# Run: pwsh -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/worker-iteration-log.Tests.ps1

BeforeDiscovery {
    # Mandatory file sharing is a Windows behaviour: elsewhere .NET uses advisory locks, so a
    # reader that asks for exclusive access does not stop a writer. $IsWindows is absent from 5.1.
    $onWindows = ($PSVersionTable.PSVersion.Major -lt 6) -or $IsWindows
}

BeforeAll {
    $script:workerPath = Join-Path $PSScriptRoot '../../scheduling/start-claude-worker.ps1'
    $script:src = Get-Content -LiteralPath $script:workerPath -Raw

    # Captures what the helpers say, in place of the worker's own Write-Log (stub first: see the
    # loader's header).
    function Write-Log { param([string]$Message, [string]$Level = 'INFO') $script:logged += "[$Level] $Message" }
    $null = . (Join-Path $PSScriptRoot 'Import-WorkerFunctions.ps1') -WorkerScriptPath $script:workerPath `
        -Name @('Open-IterationLog', 'Write-IterationLogLine', 'Close-IterationLog')

    # Invoke-Claude is read, never run: it starts a real claude session.
    $workerAst = [System.Management.Automation.Language.Parser]::ParseFile($script:workerPath, [ref]$null, [ref]$null)
    $script:invokeClaude = $workerAst.Find({
        param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Invoke-Claude'
    }, $true)

    $script:dir = Join-Path ([System.IO.Path]::GetTempPath()) "worker-iteration-log-$([guid]::NewGuid().ToString('N'))"
    New-Item -ItemType Directory -Path $script:dir | Out-Null
}

AfterAll {
    Remove-Item -LiteralPath $script:dir -Recurse -Force -ErrorAction SilentlyContinue
}

Describe 'Worker iteration log (#5646)' {
    BeforeEach {
        $script:logged = @()
        $script:path = Join-Path $script:dir "worker-iter-$([guid]::NewGuid().ToString('N')).log"
        $ErrorActionPreference = 'Stop'   # the worker's own setting (l. 75)
    }

    It 'writes every line, in order, UTF-8 without BOM, and says nothing when all went well' {
        $log = Open-IterationLog -Path $script:path
        1..50 | ForEach-Object { Write-IterationLogLine -Log $log -Line ('{"n":' + $_ + ',"t":"' + [char]0xE9 + '"}') }
        Close-IterationLog -Log $log

        $bytes = [System.IO.File]::ReadAllBytes($script:path)
        $bytes[0] | Should -Be 0x7B   # '{', no BOM
        $lines = [System.IO.File]::ReadAllLines($script:path, [System.Text.Encoding]::UTF8)
        $lines.Count | Should -Be 50
        $lines[49] | Should -Be ('{"n":50,"t":"' + [char]0xE9 + '"}')
        $script:logged.Count | Should -Be 0
    }

    It 'a line is on disk as soon as it is written: a follower reads the log during the run' {
        $log = Open-IterationLog -Path $script:path
        try {
            Write-IterationLogLine -Log $log -Line 'first event'
            @(Get-Content -LiteralPath $script:path)[0] | Should -Be 'first event'
        } finally {
            Close-IterationLog -Log $log
        }
    }

    It 'a process that asks for exclusive access during the stream costs no line' -Skip:(-not $onWindows) {
        $log = Open-IterationLog -Path $script:path
        $refused = 0
        1..60 | ForEach-Object {
            Write-IterationLogLine -Log $log -Line "event $_"
            if ($_ % 10 -eq 0) {
                try {
                    $held = [System.IO.File]::Open($script:path, 'Open', 'Read', 'None')
                    $held.Dispose()
                } catch { $refused++ }
            }
        }
        Close-IterationLog -Log $log

        $refused | Should -Be 6 -Because 'the worker holds the file: the other process waits, not the stream'
        [System.IO.File]::ReadAllLines($script:path).Count | Should -Be 60
        $script:logged.Count | Should -Be 0
    }

    It 'control: the former Add-Content form does stop the stream on that same file' -Skip:(-not $onWindows) {
        Set-Content -LiteralPath $script:path -Value 'event 0'
        $script:read = 0
        $held = [System.IO.File]::Open($script:path, 'Open', 'Read', 'None')
        try {
            { 1..5 | ForEach-Object { Add-Content -Path $script:path -Value "event $_"; $script:read++ } } | Should -Throw
        } finally {
            $held.Dispose()
        }
        $script:read | Should -Be 0
    }

    It 'the file cannot be opened: the stream is read to its end and the lost lines are reported once' {
        $log = Open-IterationLog -Path (Join-Path $script:dir 'no-such-folder/worker-iter.log')
        $script:read = 0
        { 1..7 | ForEach-Object { Write-IterationLogLine -Log $log -Line "event $_"; $script:read++ } } | Should -Not -Throw
        Close-IterationLog -Log $log

        $script:read | Should -Be 7
        $script:logged.Count | Should -Be 1
        $script:logged[0] | Should -Match '^\[WARN\] .*\(7 ligne'
    }

    It 'a write fails halfway: the stream is read to its end and the lost lines are reported once' {
        $log = Open-IterationLog -Path $script:path
        {
            1..10 | ForEach-Object {
                if ($_ -eq 7) { $log.Writer.Dispose() }
                Write-IterationLogLine -Log $log -Line "event $_"
            }
        } | Should -Not -Throw
        Close-IterationLog -Log $log

        [System.IO.File]::ReadAllLines($script:path).Count | Should -Be 6
        $log.LostLines | Should -Be 4
        $script:logged.Count | Should -Be 1
        $script:logged[0] | Should -Match '^\[WARN\] .*\(4 ligne'
    }

    It 'the file is released at the end of the iteration' {
        $log = Open-IterationLog -Path $script:path
        Write-IterationLogLine -Log $log -Line 'event'
        Close-IterationLog -Log $log
        { [System.IO.File]::Open($script:path, 'Open', 'ReadWrite', 'None').Dispose() } | Should -Not -Throw
        { Close-IterationLog -Log $log } | Should -Not -Throw
    }
}

Describe 'Worker iteration log: wiring in Invoke-Claude (#5646)' {
    It 'no Add-Content reaches the iteration file any more' {
        $script:src | Should -Not -Match 'Add-Content[^\r\n]*IterationOutputFile'
    }

    It 'the stream loop writes through the helper, and the file is closed in the finally of the same try' {
        $tries = @($script:invokeClaude.Body.FindAll({
            param($node)
            $node -is [System.Management.Automation.Language.TryStatementAst] -and
            $null -ne $node.Finally -and
            $node.Finally.Extent.Text -match 'Close-IterationLog -Log \$IterationLog'
        }, $true))
        $tries.Count | Should -Be 1
        $tries[0].Body.Extent.Text | Should -Match '--output-format stream-json'
        $tries[0].Body.Extent.Text | Should -Match 'Write-IterationLogLine -Log \$IterationLog -Line \$rawLine'

        $before = $script:invokeClaude.Extent.Text.Substring(0, $tries[0].Extent.StartOffset - $script:invokeClaude.Extent.StartOffset)
        $before | Should -Match '\$IterationLog = Open-IterationLog -Path \$IterationOutputFile\s*$'
    }
}
