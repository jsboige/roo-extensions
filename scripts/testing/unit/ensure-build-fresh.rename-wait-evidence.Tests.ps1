<#
.SYNOPSIS
    Guard + behavioural test: a build that exits 0 keeps the publish's rename-wait lines (#5161).

.DESCRIPTION
    publish-build.mjs waits out a refusal of the vintage rename on Windows -- EPERM, a handle still
    open on the freshly copied tree -- and logs every refusal plus the attempt the rename went
    through on (jsboige-mcp-servers#2096/#2098). Those lines are the measure RENAME_WAITS_MS is
    calibrated on. The helper did capture `npm run build`'s output, but on exit 0 it printed
    REBUILT and nothing else: the line reached no seat's journal, so the first seat where the
    wait paid said nothing at all.

    The repair keeps those lines as ONE [INFO] line, printed before REBUILT: the worker and the
    meta-audit log the helper's last lines as its verdict, so REBUILT has to stay the closing
    line. The exit code stays the only judge of the build -- the line is evidence, printed on
    exit 0 only and only when the publish logged a refusal.

    This file extracts the REAL function and the REAL exit-0/else block from the script (same
    extraction as ensure-build-fresh.failure-log.Tests.ps1), so it cannot drift from what ships.
    It does NOT run the script itself: that needs Win32_Process and would touch the live install.

.NOTES
    Issue #5161. Requires Pester 5+.
#>

BeforeDiscovery {
    # Evaluated at DISCOVERY: -Skip reads it before any BeforeAll runs.
    # The contract test is inactive until the parent gitlink passes ms#2098 (or when the
    # submodule is not populated). Activation keys on the rename-wait FEATURE (its
    # RENAME_WAITS_MS constant), never on the log lines the test protects: keyed on the lines,
    # a writer that reworded them would turn the test into a silent skip (independent review).
    # Only a DECLARATION counts, so a mention in a comment does not activate it. Limit: renaming
    # the constant deactivates the test -- once every checkout's gitlink is past ms#2098 (bump
    # #5171), this guard can be dropped and the contract left always on.
    $publishScriptAtDiscovery = Join-Path $PSScriptRoot '..\..\..\mcps\internal\servers\roo-state-manager\scripts\publish-build.mjs'
    $contractActive = $false
    if (Test-Path $publishScriptAtDiscovery) {
        $rawAtDiscovery = Get-Content $publishScriptAtDiscovery -Raw
        $contractActive = [bool]($rawAtDiscovery -and $rawAtDiscovery -match '(?m)^\s*(?:export\s+)?(?:const|let|var)\s+RENAME_WAITS_MS\b')
    }
}

Describe 'ensure-build-fresh rename-wait evidence (#5161)' {

    BeforeAll {
        $scriptPath = Join-Path $PSScriptRoot '..\..\..\scripts\claude\ensure-build-fresh.ps1'
        $content = Get-Content $scriptPath -Raw
        $tokens = $null
        $errors = $null
        [System.Management.Automation.Language.Parser]::ParseFile($scriptPath, [ref]$tokens, [ref]$errors)

        # Extract the REAL function bodies, so this test cannot drift from what ships.
        function Get-ScriptFunctionText([string]$Name) {
            $lines = $content -split "`r?`n"
            $start = -1
            for ($i = 0; $i -lt $lines.Count; $i++) {
                if ($lines[$i] -match "^function $Name\s*\{") { $start = $i; break }
            }
            if ($start -lt 0) { throw "$Name not found in ensure-build-fresh.ps1" }
            $depth = 0
            $end = -1
            for ($i = $start; $i -lt $lines.Count; $i++) {
                $depth += ([regex]::Matches($lines[$i], '\{')).Count
                $depth -= ([regex]::Matches($lines[$i], '\}')).Count
                if ($i -gt $start -and $depth -le 0) { $end = $i; break }
            }
            if ($end -lt 0) { throw "closing brace of $Name not found" }
            return ($lines[$start..$end] -join "`n")
        }
        . ([scriptblock]::Create((Get-ScriptFunctionText 'Write-Result')))
        . ([scriptblock]::Create((Get-ScriptFunctionText 'Test-NpmFrameLine')))
        . ([scriptblock]::Create((Get-ScriptFunctionText 'Test-ErrorLine')))
        . ([scriptblock]::Create((Get-ScriptFunctionText 'Save-BuildFailureLog')))
        . ([scriptblock]::Create((Get-ScriptFunctionText 'Get-BuildFailureReport')))
        . ([scriptblock]::Create((Get-ScriptFunctionText 'Get-PublishRenameEvidence')))

        # The build branch under test, verbatim: `if ($buildExit -eq 0) { ... } else { ... }`.
        $lines = $content -split "`r?`n"
        $start = -1
        for ($i = 0; $i -lt $lines.Count; $i++) {
            if ($lines[$i] -match '^\s*if \(\$buildExit -eq 0\) \{\s*$') { $start = $i; break }
        }
        if ($start -lt 0) { throw 'the if ($buildExit -eq 0) branch not found in ensure-build-fresh.ps1' }
        $depth = 0
        $end = -1
        for ($i = $start; $i -lt $lines.Count; $i++) {
            $depth += ([regex]::Matches($lines[$i], '\{')).Count
            $depth -= ([regex]::Matches($lines[$i], '\}')).Count
            if ($i -gt $start -and $depth -le 0) { $end = $i; break }
        }
        if ($end -lt 0) { throw 'closing brace of the build branch not found' }
        $script:buildBranch = ($lines[$start..$end] -join "`n")

        # Runs the REAL branch with the variables it reads, and returns what it printed plus the
        # exit code it decided. Write-Result writes to the information stream; 6>&1 keeps both.
        function Invoke-BuildBranch {
            param([object[]]$BuildOutput, [int]$BuildExit, [switch]$Strict, [string]$LogRoot)
            $buildOutput = $BuildOutput
            $buildExit = $BuildExit
            $RequireFresh = [bool]$Strict
            $vintageMode = $true
            $restartRequired = $false
            $RepoRoot = $LogRoot
            $exitCode = 0
            $out = @(& { . ([scriptblock]::Create($script:buildBranch)); $exitCode } 6>&1)
            [pscustomobject]@{
                Printed  = @($out | Where-Object { $_ -isnot [int] } | ForEach-Object { "$_" })
                ExitCode = @($out | Where-Object { $_ -is [int] })[-1]
            }
        }

        $script:repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path

        # The two lines publish-build.mjs writes (ms#2098, head 13b2ace5), verbatim. The em dash
        # and the arrow are built from code points: this file stays ASCII on both engines.
        $script:dash  = [string][char]0x2014
        $script:arrow = [string][char]0x2192
        $script:staging = 'D:\dev\roo-extensions\mcps\internal\servers\roo-state-manager\build-7f3e9a1c4b2d6e80.staging-4242'
        $script:vintage = 'D:\dev\roo-extensions\mcps\internal\servers\roo-state-manager\build-7f3e9a1c4b2d6e80'
        $script:refused1 = "[publish-build] rename refused (EPERM), attempt 1/4 $($script:dash) $($script:staging) $($script:arrow) $($script:vintage); trying again in 100 ms"
        $script:refused2 = "[publish-build] rename refused (EPERM), attempt 2/4 $($script:dash) $($script:staging) $($script:arrow) $($script:vintage); trying again in 250 ms"
        $script:wentThrough = '[publish-build] rename went through on attempt 3/4'

        # A publish that met no refusal at all: nothing to keep from it.
        $script:publishOnly = @(
            '> roo-state-manager@1.0.14 build'
            '> npm run clean:build && tsc && node scripts/publish-build.mjs'
            ''
            '[publish-build] published build-7f3e9a1c4b2d6e80'
            '[publish-build] marker -> build-7f3e9a1c4b2d6e80'
            '[publish-build] keep build-0e1d5a9c3b7f2e64 (live wrapper ref)'
        )

        # The contract with the submodule: the selector must still match what the writer writes.
        # Whether it runs is decided in BeforeDiscovery at the top of this file.
        $script:publishScript = Join-Path $script:repoRoot 'mcps\internal\servers\roo-state-manager\scripts\publish-build.mjs'
    }

    Context 'Behaviour: what a build that waited leaves behind' {

        It 'Keeps ONE line, verbatim, carrying the refusal and the attempt the rename went through on' {
            $output = $script:publishOnly[0..2] + @($script:refused1, $script:wentThrough) + $script:publishOnly[3..5]
            $evidence = Get-PublishRenameEvidence -Output $output

            $evidence | Should -BeExactly ($script:refused1 + ' | ' + $script:wentThrough)
            $evidence | Should -Not -Match "[`r`n]"
        }

        It 'Keeps every retry, in the order they happened' {
            $output = @($script:refused1, $script:refused2, $script:wentThrough)

            Get-PublishRenameEvidence -Output $output |
                Should -BeExactly ($script:refused1 + ' | ' + $script:refused2 + ' | ' + $script:wentThrough)
        }

        It 'Says nothing when the rename went through on the first attempt' {
            Get-PublishRenameEvidence -Output $script:publishOnly | Should -BeExactly ''
        }

        It 'A refusal whose retry found the tree already published is still evidence' {
            $output = @($script:refused1, '[publish-build] build-7f3e9a1c4b2d6e80 was published concurrently (same content) - reading that one back')

            Get-PublishRenameEvidence -Output $output | Should -BeExactly $script:refused1
        }

        It 'Does not pick the failure-path lines: the REFUSED report and the thrown refusal' {
            $output = @(
                '[publish-build] REFUSED: build-7f3e9a1c4b2d6e80, already on disk, hashes to 0123456789abcdef, not 7f3e9a1c4b2d6e80 - incomplete copy. Nothing was published; the marker was not moved. Remove it and rebuild.'
                "[publish-build] the staged tree could not be renamed into place after 4 attempt(s): EPERM $($script:dash) $($script:staging) $($script:arrow) $($script:vintage). On Windows a handle still open on a file of that tree refuses its rename."
            )

            Get-PublishRenameEvidence -Output $output | Should -BeExactly ''
        }

        It 'Nothing in, nothing out' {
            Get-PublishRenameEvidence -Output $null | Should -BeExactly ''
            Get-PublishRenameEvidence -Output @() | Should -BeExactly ''
        }
    }

    Context 'Behaviour: the exit-0 branch prints it, and nothing else moves' {

        It 'Prints ONE [INFO] line before REBUILT, and REBUILT stays the closing line' {
            $output = $script:publishOnly[0..2] + @($script:refused1, $script:wentThrough) + $script:publishOnly[3..5]
            $r = Invoke-BuildBranch -BuildOutput $output -BuildExit 0 -LogRoot $TestDrive

            $info = @($r.Printed | Where-Object { $_ -match '^\[ensure-build-fresh\]\[INFO\] ' })
            $info | Should -HaveCount 1
            $info[0] | Should -Match ([regex]::Escape($script:refused1))
            $info[0] | Should -Match ([regex]::Escape($script:wentThrough))
            $r.Printed | Should -HaveCount 2
            $r.Printed[0] | Should -Match '^\[ensure-build-fresh\]\[INFO\] '
            $r.Printed[1] | Should -Match '^\[ensure-build-fresh\]\[REBUILT\] Vintage published'
            $r.ExitCode | Should -Be 0
        }

        It 'Prints nothing new when the rename went through on the first attempt' {
            $r = Invoke-BuildBranch -BuildOutput $script:publishOnly -BuildExit 0 -LogRoot $TestDrive

            @($r.Printed | Where-Object { $_ -match '\[INFO\]' }) | Should -HaveCount 0
            $r.Printed | Should -HaveCount 1
            $r.Printed[0] | Should -Match '^\[ensure-build-fresh\]\[REBUILT\] Vintage published'
            $r.ExitCode | Should -Be 0
        }

        It 'A failed build keeps its existing path: no [INFO] line, the failure report, exit 1 under -RequireFresh' {
            $output = @($script:refused1) + @(
                '[publish-build] the staged tree could not be renamed into place after 4 attempt(s): EPERM - nothing was published; the marker was not moved. Build again.'
                'npm error code ELIFECYCLE'
            )
            $r = Invoke-BuildBranch -BuildOutput $output -BuildExit 1 -Strict -LogRoot $TestDrive

            @($r.Printed | Where-Object { $_ -match '\[INFO\]' }) | Should -HaveCount 0
            $r.Printed | Should -HaveCount 1
            $r.Printed[0] | Should -Match '^\[ensure-build-fresh\]\[WARN\] Build FAILED \(exit 1\) . proceeding on existing build\.'
            $r.ExitCode | Should -Be 1
        }
    }

    Context 'Structural guards' {

        It 'Parses the script without syntax errors' {
            $errors.Count | Should -Be 0
        }

        It 'Carries no PS7-only syntax on the path it adds: the fleet runs the helper under 5.1' {
            $tokens | Where-Object { $_.Kind -eq 'QuestionQuestion' -or $_.Kind -eq 'QuestionColon' } | Should -HaveCount 0
        }

        It 'Writes the evidence ONCE, inside the exit-0 branch, before the verdict it closes with' {
            ([regex]::Matches($content, "Write-Result 'INFO'")) | Should -HaveCount 1

            $infoIdx    = $content.IndexOf("Write-Result 'INFO'")
            $branchIdx  = $content.IndexOf('if ($buildExit -eq 0) {')
            $verdictIdx = $content.IndexOf("Write-Result 'REBUILT'")
            $infoIdx    | Should -BeGreaterThan $branchIdx
            $infoIdx    | Should -BeLessThan $verdictIdx
        }

        It 'The pre-flight re-emits every helper line: an [INFO] line reaches the journal' {
            # executor-preflight.ps1 captures the helper's output and prints it line by line; that
            # re-emission is what carries the evidence into a seat's pre-flight journal.
            $preflight = Get-Content (Join-Path $script:repoRoot 'scripts\claude\executor-preflight.ps1') -Raw
            $preflight | Should -Match 'foreach \(\$line in \$helperOutput\) \{ Write-Host \$line \}'
        }

        It 'Still selects BOTH lines publish-build.mjs writes (the selector and the writer cannot drift apart)' {
            # One check per event: with a single pooled list, either line alone satisfied the
            # assertion, so losing one of the two went unnoticed (independent review).
            # Only a LIVE log call counts -- a statement opening on console.<level>( with the marker
            # as the literal's head. A commented-out call, or the old text kept in a comment, must
            # not satisfy the contract (delta review: both calls commented out still passed).
            $writerLines = @((Get-Content $script:publishScript -Raw) -split "`r?`n")
            foreach ($logEvent in @('rename refused', 'rename went through')) {
                $marker = "[publish-build] $logEvent"
                $callPattern = '^\s*console\.(?:log|warn|error|info)\(\s*[`''"]' + [regex]::Escape($marker)
                $line = @($writerLines | Where-Object { $_ -match $callPattern }) | Select-Object -First 1
                $line | Should -Not -BeNullOrEmpty -Because "publish-build.mjs declares RENAME_WAITS_MS, so a live console call must still log the '$logEvent' event the helper selects"
                # The static head of the literal: up to the first template, else up to its closing quote.
                $rest = $line.Substring($line.IndexOf($marker))
                $cut = $rest.IndexOf('${')
                $prefix = if ($cut -gt 0) { $rest.Substring(0, $cut) } else { ($rest -split '[`''"]')[0] }
                (Get-PublishRenameEvidence -Output $prefix) | Should -BeExactly $prefix
            }
        } -Skip:(-not $contractActive)
    }
}
