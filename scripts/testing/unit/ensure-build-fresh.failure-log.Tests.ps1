<#
.SYNOPSIS
    Guard + behavioural test: a failed step of ensure-build-fresh.ps1 cites its CAUSE, not npm's frame (#4987).

.DESCRIPTION
    A failed npm step ends with npm's own frame -- `npm error path|workspace|location|command|code`
    -- which says nothing about what failed. The helper cited the last 5 raw lines of the failing
    command, and those 5 lines were exactly and only that frame (measured ai-01, 2026-11-28, after
    the bump #4986): the step that failed (clean-build.mjs, tsc or publish-build.mjs -- e.g. its
    REFUSED line) sat above the frame and was lost. A failure that did not reproduce left nothing
    to diagnose afterwards.

    The repair: ONE report function for the four failure sites (npm install, npm ci, @vibesync/core
    build, server build). It drops the frame, cites the last useful lines, and writes the COMPLETE
    output to a file whose path is printed ON THE STATUS LINE -- the one line
    executor-preflight.ps1 captures and quotes -- so a reader of that line alone can go and read
    the cause.

    This file exercises the REAL functions extracted from the script (same extraction as
    ensure-build-fresh.workspace-install.Tests.ps1), so it cannot drift from what ships. It does
    NOT run the script itself: that needs Win32_Process and would touch the live install.

.NOTES
    Issue #4987. Requires Pester 5+.
#>

Describe 'ensure-build-fresh failure report: the npm frame must not bury the cause (#4987)' {

    BeforeAll {
        $scriptPath = Join-Path $PSScriptRoot '..\..\..\scripts\claude\ensure-build-fresh.ps1'
        $content = Get-Content $scriptPath -Raw
        $tokens = $null
        $errors = $null
        [System.Management.Automation.Language.Parser]::ParseFile($scriptPath, [ref]$tokens, [ref]$errors)

        # Code tokens only: comments are Kind Comment, strings are String*.
        $codeStrings = @($tokens | Where-Object { $_.Kind -like 'String*' } | ForEach-Object { $_.Text })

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

        $script:repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path

        # The frame npm prints at the end of a failure, verbatim in the two spellings it uses.
        $script:frame = @(
            'npm error path D:\repo\mcps\internal\servers\roo-state-manager'
            'npm error workspace roo-state-manager@1.0.14'
            'npm error location D:\repo\mcps\internal\servers\roo-state-manager'
            'npm error command failed'
            'npm error command C:\WINDOWS\system32\cmd.exe /d /s /c npm run clean:build && tsc && node scripts/publish-build.mjs'
            'npm ERR! code ELIFECYCLE'
        )
        # The line that says WHY, above the frame: the refusal of publish-build.mjs.
        $script:refused = '[publish-build] REFUSED: copy hash 7f3e9a1c != id c96248ff6a7a9a0a'
    }

    Context 'Behaviour: Get-BuildFailureReport (the one report the four failure sites share)' {

        It 'Cites the cause: a REFUSED line followed by the npm frame is in the cited tail' {
            $output = @($script:refused) + $script:frame
            $report = Get-BuildFailureReport -Output $output -Label 'server-build' -RepoRoot $TestDrive

            $report | Should -Match ([regex]::Escape($script:refused))

            # The tail is what follows the header line: the cause, and nothing of the frame.
            $tail = @($report -split "`n" | Select-Object -Skip 1)
            $tail | Should -HaveCount 1
            $tail[0] | Should -BeExactly $script:refused
        }

        It 'Drops the npm frame, in both spellings npm prints it' {
            $output = @('> roo-state-manager@1.0.14 build', $script:refused) + $script:frame
            $report = Get-BuildFailureReport -Output $output -Label 'server-build' -RepoRoot $TestDrive

            $tail = @($report -split "`n" | Select-Object -Skip 1)
            $tail | Should -HaveCount 2
            $tail[0] | Should -BeExactly '> roo-state-manager@1.0.14 build'
            $tail[1] | Should -BeExactly $script:refused
            ($tail -join "`n") | Should -Not -Match '(?m)^npm (error|ERR!) (path|workspace|location|command|code)'
        }

        It 'Keeps the npm lines that are NOT frame: the filter is the issue''s, not a wider one' {
            # `npm error errno 1` and `npm ERR! Exit status 1` carry no path/workspace/location/
            # command/code key: they are what the reader needs, and they must survive.
            $output = @('npm error errno 1', 'npm ERR! Exit status 1', $script:refused) + $script:frame
            $report = Get-BuildFailureReport -Output $output -Label 'core-build' -RepoRoot $TestDrive

            $tail = @($report -split "`n" | Select-Object -Skip 1)
            $tail | Should -HaveCount 3
            $tail[0] | Should -BeExactly 'npm error errno 1'
            $tail[1] | Should -BeExactly 'npm ERR! Exit status 1'
        }

        It 'Cites the last 15 useful lines, and says how many there were' {
            $many = @(1..40 | ForEach-Object { "src/f$_.ts(1,1): error TS$_.ts" })
            $report = Get-BuildFailureReport -Output ($many + $script:frame) -Label 'core-build' -RepoRoot $TestDrive

            $lines = @($report -split "`n")
            $lines[0] | Should -Match 'Tail \(last 15 of 40 lines, npm frame dropped; first error cited above\):'
            $lines | Should -HaveCount 17
            # The first error of the chain is cited ABOVE the tail: on `clean:build && tsc &&
            # publish` the step that failed is the one that speaks first (web1, #4987).
            $lines[1] | Should -BeExactly 'src/f1.ts(1,1): error TS1.ts'
            $lines[2] | Should -BeExactly 'src/f26.ts(1,1): error TS26.ts'
            $lines[16] | Should -BeExactly 'src/f40.ts(1,1): error TS40.ts'
        }

        It 'Cites the first error of the chain even when the tail is full of later lines' {
            $output = @($script:refused) + @(1..40 | ForEach-Object { "src/f$_.ts(1,1): error TS$_.ts" }) + $script:frame
            $report = Get-BuildFailureReport -Output $output -Label 'server-build' -RepoRoot $TestDrive

            $lines = @($report -split "`n")
            $lines[0] | Should -Match 'first error cited above'
            $lines[1] | Should -BeExactly $script:refused
        }

        It 'Never cites a SUCCESS line that counts zero failures as the first error (review on PR #4989)' {
            # Success counts printed above the real cause, with a tail long enough to push it out.
            $output = @('Tests: 0 failed, 42 passed', 'Compiled successfully, 0 failed', 'Compiled with 0 errors', $script:refused) +
                @(1..19 | ForEach-Object { "src/f$_.ts(1,1): error TS$_.ts" }) + $script:frame
            $report = Get-BuildFailureReport -Output $output -Label 'server-build' -RepoRoot $TestDrive

            $lines = @($report -split "`n")
            $lines[0] | Should -Match 'first error cited above'
            $lines[1] | Should -BeExactly $script:refused
            ($lines -join "`n") | Should -Not -Match '0 failed, 42 passed'
        }

        It 'A zero count is not an error; a non-zero count and a real error still are' {
            Test-ErrorLine 'Tests: 0 failed, 42 passed' | Should -BeFalse
            Test-ErrorLine 'Compiled successfully, 0 failed' | Should -BeFalse
            Test-ErrorLine 'Found 0 errors. Watching for file changes.' | Should -BeFalse
            Test-ErrorLine 'Tests: 1 failed, 41 passed' | Should -BeTrue
            Test-ErrorLine 'src/a.ts(3,7): error TS2322: Type string is not assignable' | Should -BeTrue
            Test-ErrorLine 'Tests: 0 failed, 1 error' | Should -BeTrue
            Test-ErrorLine $script:refused | Should -BeTrue
        }

        It 'Says no npm frame when the output carries none' {
            $report = Get-BuildFailureReport -Output @($script:refused) -Label 'server-build' -RepoRoot $TestDrive

            $lines = @($report -split "`n")
            $lines[0] | Should -Match 'Tail \(last 1 of 1 lines, no npm frame\):'
            $lines[1] | Should -BeExactly $script:refused
        }

        It 'Does not repeat the first error when the cited tail already carries it' {
            $report = Get-BuildFailureReport -Output @($script:refused, 'npm error errno 1') -Label 'server-build' -RepoRoot $TestDrive

            $lines = @($report -split "`n")
            $lines[0] | Should -Not -Match 'first error cited above'
            (@($lines | Where-Object { $_ -eq $script:refused })).Count | Should -Be 1
        }

        It 'Cites the frame rather than nothing when the output is nothing else' {
            $report = Get-BuildFailureReport -Output $script:frame -Label 'npm-ci' -RepoRoot $TestDrive

            $lines = @($report -split "`n")
            $lines[0] | Should -Match 'Tail \(last 6 of 6 lines, npm frame only\):'
            $lines | Should -HaveCount 7
        }

        It 'Says (no output) rather than an empty tail' {
            $report = Get-BuildFailureReport -Output @() -Label 'npm-install' -RepoRoot $TestDrive

            $report | Should -Match 'Tail'
            $report | Should -Match '\(no output\)'
        }

        It 'Writes the COMPLETE output -- frame and blank lines included -- to the file it names' {
            $output = @('', '> build', $script:refused) + $script:frame
            $report = Get-BuildFailureReport -Output $output -Label 'server-build' -RepoRoot $TestDrive

            $m = [regex]::Match($report, 'Full output: (.+?)\. Tail')
            $m.Success | Should -BeTrue
            $path = $m.Groups[1].Value
            Test-Path -LiteralPath $path | Should -BeTrue

            # The file holds EVERY line, not the cited ones only.
            $written = @([System.IO.File]::ReadAllLines($path))
            $written | Should -HaveCount $output.Count
            $written[0] | Should -BeExactly ''
            $written[1] | Should -BeExactly '> build'
            $written[$written.Count - 1] | Should -BeExactly $script:frame[-1]

            # UTF-8 without BOM (a BOM would make the first line unreadable to a reader).
            $bytes = [System.IO.File]::ReadAllBytes($path)
            $bytes[0] | Should -Not -Be 0xEF
        }

        It 'Names the file in outputs/ under the repo, with the step in its name' {
            $report = Get-BuildFailureReport -Output @($script:refused) -Label 'server-build' -RepoRoot $TestDrive

            $m = [regex]::Match($report, 'Full output: (.+?)\. Tail')
            $path = $m.Groups[1].Value
            $path | Should -Match 'outputs[\\/]ensure-build-fresh[\\/]ensure-build-fresh-\d{8}T\d{9}Z-server-build\.log$'
        }

        It 'Prints the path on the status line itself, so a reader of that line can find the cause' {
            # executor-preflight.ps1 captures exactly ONE line of the helper and quotes it in its
            # [BUILD-FAILED] verdict: the path has to ride on that line, not on a line after it.
            $output = @($script:refused) + $script:frame
            $report = Get-BuildFailureReport -Output $output -Label 'server-build' -RepoRoot $TestDrive

            $printed = @(& { Write-Result 'WARN' "Build FAILED (exit 1) - proceeding on existing build. $report" } 6>&1 | ForEach-Object { "$_" })
            $printed | Should -HaveCount 1
            $printed[0] | Should -Match '^\[ensure-build-fresh\]\[WARN\] Build FAILED \(exit 1\) - proceeding on existing build\. Full output: .+\.log\. Tail'
            $printed[0] | Should -Match ([regex]::Escape($script:refused))
        }

        It 'Falls back to the temp dir when the repo cannot take outputs/' {
            $blocked = Join-Path $TestDrive 'blocked'
            New-Item -ItemType Directory -Path $blocked -Force | Out-Null
            # A FILE named outputs: the directory under it can never be created.
            New-Item -ItemType File -Path (Join-Path $blocked 'outputs') -Force | Out-Null

            $report = Get-BuildFailureReport -Output @($script:refused) -Label 'npm-install' -RepoRoot $blocked

            $m = [regex]::Match($report, 'Full output: (.+?)\. Tail')
            $m.Success | Should -BeTrue
            $path = $m.Groups[1].Value
            try {
                $tempDir = Join-Path ([System.IO.Path]::GetTempPath()) 'ensure-build-fresh'
                $path | Should -BeLike "$tempDir*"
                Test-Path -LiteralPath $path | Should -BeTrue
            } finally {
                if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
            }
        }

        It 'Says NOT WRITTEN when the complete output could not be kept anywhere' {
            function Save-BuildFailureLog { return '' }

            $report = Get-BuildFailureReport -Output @($script:refused) -Label 'server-build' -RepoRoot $TestDrive

            $report | Should -Match 'Full output: NOT WRITTEN'
            $report | Should -Match ([regex]::Escape($script:refused))
        }
    }

    Context 'Structural guards (token level)' {

        It 'Parses the script without syntax errors' {
            $errors.Count | Should -Be 0
        }

        It 'Carries no PS7-only syntax: the fleet runs it under Windows PowerShell 5.1 (#2368)' {
            $tokens | Where-Object { $_.Kind -eq 'QuestionQuestion' -or $_.Kind -eq 'QuestionColon' } | Should -HaveCount 0
        }

        It 'The four failing steps share the ONE report: no raw last-5 tail is left' {
            # The 5 raw lines were the defect: they were the frame, every time.
            ([regex]::Matches($content, 'Select-Object -Last 5')) | Should -HaveCount 0
            ([regex]::Matches($content, 'Get-BuildFailureReport -Output ')) | Should -HaveCount 4
        }

        It 'Each failing step writes its own labelled log' {
            $order = @(
                @{ Command = 'cmd /c "npm install 2>&1"';                             Label = 'npm-install' },
                @{ Command = 'cmd /c "npm ci 2>&1"';                                  Label = 'npm-ci' },
                @{ Command = 'cmd /c "npm run build --workspace @vibesync/core 2>&1"'; Label = 'core-build' },
                @{ Command = 'cmd /c "npm run build 2>&1"';                           Label = 'server-build' }
            )
            for ($i = 0; $i -lt $order.Count; $i++) {
                $start = $content.IndexOf($order[$i].Command)
                $start | Should -BeGreaterThan 0
                $end = if ($i -lt $order.Count - 1) { $content.IndexOf($order[$i + 1].Command) } else { $content.Length }
                $segment = $content.Substring($start, $end - $start)
                # Single-quoted so \$ is the REGEX escape of a literal $ (the call sites pass variables).
                $segment | Should -Match ('Get-BuildFailureReport -Output \$\w+ -Label ''' + $order[$i].Label + ''' -RepoRoot \$RepoRoot')
                ([regex]::Matches($segment, 'Get-BuildFailureReport -Output ')).Count | Should -Be 1
            }
        }

        It 'A failed server build stays a WARN that proceeds on the existing build, with the same exit codes' {
            $content | Should -Match 'Write-Result ''WARN'' "Build FAILED \(exit \$buildExit\) . proceeding on existing build\. \$buildReport"'
            # The exit path is untouched: 1 under -RequireFresh, 0 otherwise.
            $buildIdx = $content.IndexOf("Write-Result 'WARN' `"Build FAILED")
            $exitIdx  = $content.IndexOf('$exitCode = if ($RequireFresh) { 1 } else { 0 }', $buildIdx)
            $exitIdx | Should -BeGreaterThan $buildIdx
        }

        It 'A failed workspace step still fails through the fail-closed helper, not a bare WARN' {
            # The report is what the helper quotes; the verdict is still the helper's.
            $content | Should -Match "Exit-WorkspaceStepFailed `"'npm install' failed"
            $content | Should -Match "Exit-WorkspaceStepFailed `"'npm ci' failed"
            $content | Should -Match "Exit-WorkspaceStepFailed `"Core build FAILED"
            $content | Should -Match 'function Exit-WorkspaceStepFailed'
            $helperBody = [regex]::Match($content, '(?s)function Exit-WorkspaceStepFailed \{.*?\r?\n\}').Value
            $helperBody | Should -Match 'if \(\$Refused -or \$RequireFresh\) \{ exit 1 \}'
        }

        It 'The directory that keeps the complete output stays gitignored' {
            # A build log can carry whatever npm printed, registry URLs included: it must never
            # reach a commit.
            $null = & git -C $script:repoRoot check-ignore --quiet 'outputs/ensure-build-fresh/probe.log'
            $LASTEXITCODE | Should -Be 0
        } -Skip:(-not (Get-Command git -ErrorAction SilentlyContinue))
    }
}
