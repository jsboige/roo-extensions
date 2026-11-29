# Exercise the real Read-Queue / Write-Queue functions against a disposable queue.
BeforeAll {
    $src = Get-Content (Join-Path $PSScriptRoot '../../scheduling/vibe-feeder.ps1') -Raw
    $script:queueFunction = [regex]::Match($src, '(?ms)^function Write-Queue \{\r?\n.*?^\}').Value
    if (-not $script:queueFunction) { throw 'Write-Queue not found' }
    $readFunction = [regex]::Match($src, '(?ms)^function Read-Queue \{\r?\n.*?^\}').Value
    if (-not $readFunction) { throw 'Read-Queue not found' }
    $digestFunction = [regex]::Match($src, '(?ms)^function Get-QueueDigest \{\r?\n.*?^\}').Value
    if (-not $digestFunction) { throw 'Get-QueueDigest not found' }
    Invoke-Expression $digestFunction
    Invoke-Expression $readFunction
    Invoke-Expression $script:queueFunction
    function Write-FeederLog { param([string]$Level, [string]$Text) $script:feederLog += "$Level $Text" }
}
Describe 'Feeder queue publication' {
    It 'publishes through a same-directory temporary file and atomic replacement' {
        $script:queueFunction | Should -Match '\[IO\.File\]::Replace'
    }
    BeforeEach {
        $script:QueuePath = Join-Path $TestDrive 'queue.json'
        $script:QueueSeenDigest = $null
        $script:feederLog = @()
        [IO.File]::WriteAllText($script:QueuePath, '{"grains":[{"id":"old"}]}')
    }
    It 'preserves the old queue if JSON serialization fails' {
        $null = Read-Queue
        $queue = [pscustomobject]@{ grains = @([pscustomobject]@{ id = 'new' }) }
        Mock ConvertTo-Json { throw 'serialization failed' }
        { Write-Queue -Queue $queue } | Should -Throw
        [IO.File]::ReadAllText($script:QueuePath) | Should -Be '{"grains":[{"id":"old"}]}'
    }
    It 'replaces an existing queue with valid JSON after a read' {
        $null = Read-Queue
        Write-Queue -Queue ([pscustomobject]@{ grains = @([pscustomobject]@{ id = 'new' }) })
        $actual = [IO.File]::ReadAllText($script:QueuePath) | ConvertFrom-Json
        $actual.grains[0].id | Should -Be 'new'
    }
}
Describe 'Feeder queue compare-before-publish (#4946)' {
    BeforeEach {
        $script:QueuePath = Join-Path $TestDrive 'queue.json'
        $script:QueueSeenDigest = $null
        $script:feederLog = @()
        [IO.File]::WriteAllText($script:QueuePath, '{"grains":[{"id":"g1"},{"id":"g2"}]}')
    }
    It 'keeps the bytes of a writer that published between our read and our write' {
        $q = Read-Queue
        $external = '{"grains":[{"id":"g1"},{"id":"g2"},{"id":"g3"}]}'
        [IO.File]::WriteAllText($script:QueuePath, $external)
        $out = [ordered]@{ grains = @(@($q.grains) | Where-Object { $_.id -ne 'g1' }) }
        { Write-Queue -Queue $out } | Should -Throw -ExpectedMessage 'QUEUE_CHANGED*'
        [IO.File]::ReadAllText($script:QueuePath) | Should -Be $external
        ($script:feederLog -join "`n") | Should -Match 'QUEUE_CHANGED: publication refusee \(file reecrite'
    }
    It 'refuses to publish when no read happened' {
        { Write-Queue -Queue ([ordered]@{ grains = @() }) } | Should -Throw -ExpectedMessage 'QUEUE_CHANGED*'
        [IO.File]::ReadAllText($script:QueuePath) | Should -Be '{"grains":[{"id":"g1"},{"id":"g2"}]}'
    }
    It 'refuses to recreate a queue that vanished after the read' {
        $null = Read-Queue
        [IO.File]::Delete($script:QueuePath)
        { Write-Queue -Queue ([ordered]@{ grains = @() }) } | Should -Throw -ExpectedMessage 'QUEUE_CHANGED*'
        [IO.File]::Exists($script:QueuePath) | Should -BeFalse
        @(Get-ChildItem -LiteralPath $TestDrive -Filter '.queue-*.tmp' -Force).Count | Should -Be 0
    }
    It 'accepts successive writes of its own after one read' {
        $q = Read-Queue
        Write-Queue -Queue ([ordered]@{ grains = @(@($q.grains) | Where-Object { $_.id -ne 'g1' }) })
        Write-Queue -Queue ([ordered]@{ grains = @() })
        (([IO.File]::ReadAllText($script:QueuePath) | ConvertFrom-Json).grains).Count | Should -Be 0
    }
    It 'refuses after a re-read failed, even if an older digest was held' {
        $null = Read-Queue
        [IO.File]::WriteAllText($script:QueuePath, '')
        Read-Queue | Should -BeNullOrEmpty
        { Write-Queue -Queue ([ordered]@{ grains = @() }) } | Should -Throw -ExpectedMessage 'QUEUE_CHANGED*'
    }
}
