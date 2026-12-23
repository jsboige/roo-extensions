<#
.SYNOPSIS
    Guards the end-of-CI census of Pester tests skipped in every job (#5661).

.DESCRIPTION
    The census (scripts/testing/census-pester-skipped.ps1) reads the NUnit results
    each Pester job uploads and fails on a test skipped in every job that reported
    it, unless the test is declared in scripts/testing/pester-skip-exemptions.txt.
    The behaviour tests RUN the script against synthetic artifact trees built in
    $TestDrive: declared -> green, undeclared -> red naming file and test, a test
    skipped in one job and run in another -> not flagged, missing/empty job
    artifact -> red naming the job, no result at all -> red, reasonless exemption
    -> red, stale exemption -> warning only.

    The wiring tests read the REAL .github/workflows/ci.yml: every job whose lines
    invoke run-pester-tests.ps1 must upload its results and be named in the
    pester-census job's `needs` (a Windows suite wired without a step is what #5661
    measured; the census fails on the missing job, and this test says which line
    is missing before CI even runs).
#>

Describe 'census-pester-skipped.ps1 (#5661)' {
    BeforeAll {
        $script:repoRoot = Join-Path $PSScriptRoot '../../..'
        $script:census = Join-Path $script:repoRoot 'scripts/testing/census-pester-skipped.ps1'
        $script:exemptionsReal = Join-Path $script:repoRoot 'scripts/testing/pester-skip-exemptions.txt'
        $script:ciPath = Join-Path $script:repoRoot '.github/workflows/ci.yml'
        $script:pwsh = (Get-Process -Id $PID).Path
        $script:linuxRoot = '/home/runner/work/roo-extensions/roo-extensions'
        $script:winRoot = 'D:\a\roo-extensions\roo-extensions'

        $script:workflow = @(
            'on: [push]'
            'jobs:'
            '  check-submodule-pointer:'
            '    runs-on: ubuntu-latest'
            '    steps:'
            '      - run: echo nothing'
            '  unit-pester:'
            '    runs-on: ubuntu-latest'
            '    steps:'
            '      # a comment naming the runner is not a step'
            '      - run: ./scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit -CI'
            '  marshall-scripts-pester:'
            '    runs-on: windows-latest'
            '    steps:'
            '      - run: ./scripts/testing/run-pester-tests.ps1 -Path scripts/scheduling/x.Tests.ps1 -CI'
            '  scheduling-harness:'
            '    runs-on: ubuntu-latest'
            '    steps:'
            '      - run: pwsh -File scripts/testing/run-pester-tests.ps1 -Path scripts/scheduling/y.Tests.ps1 -CI'
            '  # commented-out-job:'
            '  #   steps:'
            '  #     - run: ./scripts/testing/run-pester-tests.ps1 -Path nope.Tests.ps1'
            '  other-job:'
            '    runs-on: ubuntu-latest'
            '    steps:'
            '      # - run: ./scripts/testing/run-pester-tests.ps1 -Path scripts/testing/old.Tests.ps1 -CI'
            '      - run: echo other'
        ) -join "`n"

        function script:New-CensusFixture {
            param([Parameter(Mandatory = $true)][string]$Root)
            New-Item -ItemType Directory -Path $Root -Force | Out-Null
            $wf = Join-Path $Root 'workflow.yml'
            [IO.File]::WriteAllText($wf, $script:workflow, (New-Object System.Text.UTF8Encoding($false)))
            return [pscustomobject]@{ Root = $Root; Workflow = $wf }
        }

        # Writes one NUnit result file shaped like the Pester 6 output the runner writes:
        # <test-results>/test-suite[TestSuiteName]/results/test-suite[file path]/results/test-case.
        function script:Add-Result {
            param(
                [string]$Root, [string]$Job, [string]$XmlName, [string]$Cwd, [string]$TestFile,
                [object[]]$Cases, [string]$Sub = ''
            )
            $dir = if ($Sub) { Join-Path (Join-Path $Root "pester-results-$Job") $Sub } else { Join-Path $Root "pester-results-$Job" }
            New-Item -ItemType Directory -Path $dir -Force | Out-Null
            $lines = New-Object System.Collections.Generic.List[string]
            $lines.Add('<?xml version="1.0" encoding="utf-8" standalone="no"?>')
            $lines.Add('<test-results name="suite" total="' + $Cases.Count + '">')
            $lines.Add('  <environment cwd="' + $Cwd + '" />')
            $lines.Add('  <test-suite type="TestFixture" name="suite">')
            $lines.Add('    <results>')
            $lines.Add('      <test-suite type="TestFixture" name="' + $TestFile + '" description="' + $TestFile + '">')
            $lines.Add('        <results>')
            foreach ($c in $Cases) {
                if ($c.Ran) { $success = 'True'; $result = 'Success'; $executed = 'True' }
                else { $success = 'False'; $result = 'Ignored'; $executed = 'False' }
                $lines.Add('          <test-case description="d" name="' + $c.Name + '" success="' + $success + '" result="' + $result + '" executed="' + $executed + '" />')
            }
            $lines.Add('        </results>')
            $lines.Add('      </test-suite>')
            $lines.Add('    </results>')
            $lines.Add('  </test-suite>')
            $lines.Add('</test-results>')
            [IO.File]::WriteAllText((Join-Path $dir $XmlName), ($lines -join "`n"), (New-Object System.Text.UTF8Encoding($false)))
        }

        # The standard tree: three Pester jobs, one non-Pester job and one commented-out
        # job (neither of them may be expected). 'suite.windows only' skips on unit-pester
        # and runs on marshall (not skipped everywhere); 'suite.needs wsl' skips in both.
        # The marshall result sits in a 'pester' sub-directory, like upload-artifact v4
        # stores a directory, and uses Windows paths and a Windows cwd.
        function script:New-StandardFixture {
            param([Parameter(Mandatory = $true)][string]$Name)
            $fx = New-CensusFixture -Root (Join-Path $TestDrive $Name)
            $unitFile = "$($script:linuxRoot)/scripts/testing/unit/foo.Tests.ps1"
            $winFile = "$($script:winRoot)\scripts\testing\unit\foo.Tests.ps1"
            Add-Result -Root $fx.Root -Job 'unit-pester' -XmlName 'a.xml' -Cwd $script:linuxRoot -TestFile $unitFile -Cases @(
                @{ Name = 'suite.passes everywhere'; Ran = $true }
                @{ Name = 'suite.windows only'; Ran = $false }
                @{ Name = 'suite.needs wsl'; Ran = $false })
            Add-Result -Root $fx.Root -Job 'marshall-scripts-pester' -XmlName 'b.xml' -Sub 'pester' -Cwd $script:winRoot -TestFile $winFile -Cases @(
                @{ Name = 'suite.passes everywhere'; Ran = $true }
                @{ Name = 'suite.windows only'; Ran = $true }
                @{ Name = 'suite.needs wsl'; Ran = $false })
            Add-Result -Root $fx.Root -Job 'scheduling-harness' -XmlName 'c.xml' -Cwd $script:linuxRoot -TestFile "$($script:linuxRoot)/scripts/scheduling/y.Tests.ps1" -Cases @(
                @{ Name = 'other.passes'; Ran = $true })
            $exempt = Join-Path $fx.Root 'exemptions.txt'
            [IO.File]::WriteAllText($exempt, "# fixture`nscripts/testing/unit/foo.Tests.ps1::suite.needs wsl | needs a running WSL distro`n", (New-Object System.Text.UTF8Encoding($false)))
            $fx | Add-Member -NotePropertyName Exemptions -NotePropertyValue $exempt
            return $fx
        }

        function script:Invoke-Census {
            param([string]$ArtifactsDir, [string]$WorkflowFile, [string]$ExemptionsFile, [string]$NeedsJson = '')
            $argv = @('-NoProfile', '-File', $script:census, '-ArtifactsDir', $ArtifactsDir, '-WorkflowFile', $WorkflowFile, '-ExemptionsFile', $ExemptionsFile)
            if ($NeedsJson) { $argv += @('-NeedsJson', $NeedsJson) }
            $out = & $script:pwsh @argv 2>&1 | Out-String
            return [pscustomobject]@{ ExitCode = $LASTEXITCODE; Output = $out }
        }
    }

    It 'passes when the only test skipped everywhere is declared, and never flags a test run in another job' {
        $fx = New-StandardFixture 'declared'
        $r = Invoke-Census -ArtifactsDir $fx.Root -WorkflowFile $fx.Workflow -ExemptionsFile $fx.Exemptions
        $r.ExitCode | Should -Be 0
        $r.Output | Should -Not -Match '::error::'
        $r.Output | Should -Match '4 distinct test\(s\) in 3 job\(s\)'
        $r.Output | Should -Match '1 skipped in every job, 1 declared, 0 failure'
        # the commented-out job and the non-Pester job are not expected: no artifact for them
        $r.Output | Should -Not -Match 'other-job|commented-out-job|check-submodule-pointer'
    }

    It 'fails naming file and test when a test skipped everywhere is not declared' {
        $fx = New-StandardFixture 'undeclared'
        [IO.File]::WriteAllText($fx.Exemptions, "# nothing declared`n", (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-Census -ArtifactsDir $fx.Root -WorkflowFile $fx.Workflow -ExemptionsFile $fx.Exemptions
        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match '::error::pester census: test skipped in every job that reported it and not declared'
        $r.Output | Should -Match 'scripts/testing/unit/foo\.Tests\.ps1::suite\.needs wsl'
        $r.Output | Should -Match 'jobs: marshall-scripts-pester, unit-pester'
        # a test skipped on the ubuntu job and run on the windows job is not "skipped everywhere"
        $r.Output | Should -Not -Match 'suite\.windows only'
        $r.Output | Should -Not -Match 'suite\.passes everywhere'
    }

    It 'fails naming the job when a Pester job left no artifact at all' {
        $fx = New-StandardFixture 'missing-dir'
        Remove-Item -LiteralPath (Join-Path $fx.Root 'pester-results-marshall-scripts-pester') -Recurse -Force
        $r = Invoke-Census -ArtifactsDir $fx.Root -WorkflowFile $fx.Workflow -ExemptionsFile $fx.Exemptions
        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match "::error::pester census: job 'marshall-scripts-pester' runs Pester but left no NUnit result \(artifact pester-results-marshall-scripts-pester missing or empty"
    }

    It 'fails naming the job when its artifact directory holds no result file' {
        $fx = New-StandardFixture 'empty-dir'
        Get-ChildItem -LiteralPath (Join-Path $fx.Root 'pester-results-scheduling-harness') -File | Remove-Item -Force
        $r = Invoke-Census -ArtifactsDir $fx.Root -WorkflowFile $fx.Workflow -ExemptionsFile $fx.Exemptions
        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match "job 'scheduling-harness' runs Pester but left no NUnit result"
    }

    It 'fails when there is no result at all' {
        $fx = New-CensusFixture -Root (Join-Path $TestDrive 'nothing')
        $exempt = Join-Path $fx.Root 'exemptions.txt'
        [IO.File]::WriteAllText($exempt, "# empty`n", (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-Census -ArtifactsDir $fx.Root -WorkflowFile $fx.Workflow -ExemptionsFile $exempt
        $r.ExitCode | Should -Be 1
        foreach ($job in @('unit-pester', 'marshall-scripts-pester', 'scheduling-harness')) {
            $r.Output | Should -Match "job '$job' runs Pester but left no NUnit result"
        }
    }

    It 'fails when a result file holds no test case at all' {
        $fx = New-StandardFixture 'no-cases'
        # the job's only result file is empty: no test case is readable from it
        Get-ChildItem -LiteralPath (Join-Path $fx.Root 'pester-results-scheduling-harness') -File | Remove-Item -Force
        Add-Result -Root $fx.Root -Job 'scheduling-harness' -XmlName 'empty.xml' -Cwd $script:linuxRoot -TestFile "$($script:linuxRoot)/scripts/scheduling/z.Tests.ps1" -Cases @()
        $r = Invoke-Census -ArtifactsDir $fx.Root -WorkflowFile $fx.Workflow -ExemptionsFile $fx.Exemptions
        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match "job 'scheduling-harness': \d+ result file\(s\) .* hold no test case at all"
    }

    It 'rejects an exemption without a reason instead of reading it as a declaration' {
        $fx = New-StandardFixture 'no-reason'
        [IO.File]::WriteAllText($fx.Exemptions, "scripts/testing/unit/foo.Tests.ps1::suite.needs wsl`n", (New-Object System.Text.UTF8Encoding($false)))
        $r = Invoke-Census -ArtifactsDir $fx.Root -WorkflowFile $fx.Workflow -ExemptionsFile $fx.Exemptions
        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'exemption without a reason'
        $r.Output | Should -Match '::error::pester census: test skipped in every job that reported it and not declared'
    }

    It 'warns, and stays green, when a declared exemption matches no skipped test any more' {
        $fx = New-StandardFixture 'stale'
        [IO.File]::AppendAllText($fx.Exemptions, "scripts/testing/unit/foo.Tests.ps1::suite.gone | was skipped once`n")
        $r = Invoke-Census -ArtifactsDir $fx.Root -WorkflowFile $fx.Workflow -ExemptionsFile $fx.Exemptions
        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match '::warning::pester census: declared exemption matches no test skipped everywhere'
        $r.Output | Should -Match 'scripts/testing/unit/foo\.Tests\.ps1::suite\.gone'
        $r.Output | Should -Match '1 declared, 0 failure'
    }

    It 'stays green when the needs context reports every expected job as success' {
        $fx = New-StandardFixture 'needs-success'
        $needs = '{"unit-pester":{"result":"success"},"marshall-scripts-pester":{"result":"success"},"scheduling-harness":{"result":"success"}}'
        $r = Invoke-Census -ArtifactsDir $fx.Root -WorkflowFile $fx.Workflow -ExemptionsFile $fx.Exemptions -NeedsJson $needs
        $r.ExitCode | Should -Be 0
        $r.Output | Should -Not -Match 'ended in|absent from needs'
    }

    It 'names a needed job that did not succeed and stays red, before the skipped-everywhere lines' {
        $fx = New-StandardFixture 'needs-failure'
        [IO.File]::WriteAllText($fx.Exemptions, "# nothing declared`n", (New-Object System.Text.UTF8Encoding($false)))
        $needs = '{"unit-pester":{"result":"success"},"marshall-scripts-pester":{"result":"failure"},"scheduling-harness":{"result":"success"}}'
        $r = Invoke-Census -ArtifactsDir $fx.Root -WorkflowFile $fx.Workflow -ExemptionsFile $fx.Exemptions -NeedsJson $needs
        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match "::error::pester census: job 'marshall-scripts-pester' ended in failure: tests it never reached are listed below as skipped"
        $stateAt = $r.Output.IndexOf("job 'marshall-scripts-pester' ended in failure")
        $testAt = $r.Output.IndexOf('::error::pester census: test skipped in every job')
        $stateAt | Should -BeGreaterThan -1
        $testAt | Should -BeGreaterThan -1
        $stateAt | Should -BeLessThan $testAt -Because 'the job state is printed first, the list of unreached tests follows'
        $r.Output | Should -Not -Match "job 'unit-pester' ended in"
    }

    It 'names an expected Pester job missing from the needs context' {
        $fx = New-StandardFixture 'needs-absent'
        $needs = '{"unit-pester":{"result":"success"},"scheduling-harness":{"result":"success"}}'
        $r = Invoke-Census -ArtifactsDir $fx.Root -WorkflowFile $fx.Workflow -ExemptionsFile $fx.Exemptions -NeedsJson $needs
        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match "::error::pester census: job 'marshall-scripts-pester' runs Pester but is absent from needs"
    }

    It 'fails when the needs context is not valid JSON' {
        $fx = New-StandardFixture 'needs-bad-json'
        $r = Invoke-Census -ArtifactsDir $fx.Root -WorkflowFile $fx.Workflow -ExemptionsFile $fx.Exemptions -NeedsJson '{not json'
        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'needs json unreadable \(-NeedsJson\)'
    }

    It 'derives the expected jobs from the real ci.yml: each Pester job uploads its results and is in pester-census needs' {
        $lines = [IO.File]::ReadAllLines($script:ciPath)
        $jobs = @{}
        $current = $null
        $inJobs = $false
        foreach ($line in $lines) {
            if ($line -match '^jobs:\s*$') { $inJobs = $true; continue }
            if (-not $inJobs) { continue }
            if ($line -match '^\S' -and $line -notmatch '^#') { break }
            if ($line -match '^  ([A-Za-z0-9_-]+):\s*$') {
                $current = $Matches[1]
                $jobs[$current] = New-Object System.Collections.Generic.List[string]
                continue
            }
            if ($current) { $jobs[$current].Add($line) }
        }
        $pesterJobs = @($jobs.Keys | Where-Object {
                @($jobs[$_] | Where-Object { $_ -notmatch '^\s*#' -and $_ -match 'run-pester-tests\.ps1' }).Count -gt 0
            } | Sort-Object)
        $pesterJobs.Count | Should -BeGreaterThan 0
        $jobs.ContainsKey('pester-census') | Should -BeTrue
        $censusText = $jobs['pester-census'] -join "`n"
        $censusText | Should -Match 'census-pester-skipped\.ps1'
        $censusText | Should -Match 'pester-skip-exemptions\.txt'
        $censusText | Should -Match "-NeedsJson\s+'\$\{\{\s*toJSON\(needs\)\s*\}\}'" -Because 'the census receives the needs context to name jobs that did not succeed'
        $needsLine = @($jobs['pester-census'] | Where-Object { $_ -match '^\s+needs:' }) -join ' '
        $needsLine | Should -Not -BeNullOrEmpty -Because 'pester-census needs the Pester jobs to wait for their artifacts'
        foreach ($job in $pesterJobs) {
            $text = $jobs[$job] -join "`n"
            $text | Should -Match ('name: pester-results-\$\{\{ github\.job \}\}') -Because "job '$job' invokes run-pester-tests.ps1 and must upload its results"
            $text | Should -Match 'scripts/testing/run-pester-tests\.ps1' -Because "job '$job' is a Pester job"
            $needsLine | Should -Match ([regex]::Escape($job)) -Because "pester-census must wait for job '$job'"
        }
    }

    It 'ships the real exemptions file readable by the census: one reason per line, files exist' {
        $raw = [IO.File]::ReadAllLines($script:exemptionsReal)
        $declared = @($raw | Where-Object { $_.Trim() -and -not $_.Trim().StartsWith('#') })
        $declared.Count | Should -BeGreaterThan 0
        foreach ($line in $declared) {
            $line | Should -Match '^[^|]+\S::\S.* \| \S' -Because 'an exemption is <file>::<test> | <reason>'
            $file = ($line -split '::', 2)[0].Trim()
            Test-Path -LiteralPath (Join-Path $script:repoRoot $file) -PathType Leaf | Should -BeTrue -Because "declared file '$file' must exist in the repo"
        }
    }
}
