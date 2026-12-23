<#
.SYNOPSIS
    End-of-CI census of the Pester tests skipped in EVERY job (#5661).

.DESCRIPTION
    Every job that runs run-pester-tests.ps1 uploads its NUnit results as the
    artifact pester-results-<job>. This script reads them all and fails when:

      - a test skipped in every job that reported it (ignored / not executed) is
        not declared in the exemptions file;
      - a job expected to run Pester left no result (artifact missing or empty);
      - no result was found at all, or a result file cannot be read.

    The expected jobs are DERIVED from the workflow file: every job whose lines
    invoke run-pester-tests.ps1 must have left an artifact directory. There is no
    second list of steps to keep by hand (a test wired in a step that no longer
    runs stays visible as "skipped everywhere" instead of vanishing).

    Exemptions file, one declaration per line:
        <file relative to the repo root>::<test name> | <reason>
    `#` starts a comment line. A declaration without a reason is an error. A
    declaration that matches no skipped test is reported as a stale warning,
    never a failure (a test that starts running is good news).

    Exit 0 = every test skipped everywhere is declared; exit 1 = undeclared
    skipped test(s), missing artifact, unreadable or empty result set.

.PARAMETER ArtifactsDir
    Directory holding one sub-directory per uploaded artifact, named
    pester-results-<job> (as left by actions/download-artifact with a pattern).

.PARAMETER WorkflowFile
    Workflow file whose Pester jobs are expected.

.PARAMETER ExemptionsFile
    Declared exemptions.

.PARAMETER NeedsJson
    The CI `needs` context as JSON (`toJSON(needs)`). When given, the state of every
    expected job is checked: a job that did not succeed (failure, cancelled,
    skipped) is named first -- the tests it never reached are listed below as
    "skipped in every job" -- and keeps the census red; an expected job absent
    from the context is named too.

.EXAMPLE
    pwsh -File scripts/testing/census-pester-skipped.ps1 -ArtifactsDir pester-artifacts -WorkflowFile .github/workflows/ci.yml -ExemptionsFile scripts/testing/pester-skip-exemptions.txt
#>
param(
    [Parameter(Mandatory = $true)][string]$ArtifactsDir,
    [Parameter(Mandatory = $true)][string]$WorkflowFile,
    [Parameter(Mandatory = $true)][string]$ExemptionsFile,
    [string]$NeedsJson = ''
)
$ErrorActionPreference = 'Stop'

function Get-PesterJobIds {
    # Job ids sit at two-space indent under `jobs:`; a job is a Pester job when one of
    # its lines (not a comment) invokes the runner: a commented-out step is not a step,
    # and a comment that names the runner is not a job.
    param([Parameter(Mandatory = $true)][string]$File)
    $ids = New-Object System.Collections.Generic.List[string]
    $inJobs = $false
    $current = ''
    foreach ($line in [IO.File]::ReadAllLines($File)) {
        if ($line -match '^jobs:\s*$') { $inJobs = $true; $current = ''; continue }
        if (-not $inJobs) { continue }
        if ($line -match '^\s*$' -or $line -match '^\s*#') { continue }
        if ($line -match '^\S') { $inJobs = $false; $current = ''; continue }
        if ($line -match '^  ([A-Za-z0-9_-]+):\s*$') { $current = $Matches[1]; continue }
        if ($current -and $line -match 'run-pester-tests\.ps1') {
            if (-not $ids.Contains($current)) { $ids.Add($current) }
        }
    }
    return $ids
}

function ConvertTo-RepoRelativePath {
    # The file-level suite name is an absolute path; the environment node carries the
    # runner's working directory (= the repository root in CI). Comes back with forward
    # slashes, so a Windows and a Linux job name the same file the same way.
    param([Parameter(Mandatory = $true)][string]$Path, [string]$Cwd = '')
    $p = $Path -replace '\\', '/'
    $c = ($Cwd -replace '\\', '/').TrimEnd('/')
    if ($c -and $p.StartsWith($c + '/', [StringComparison]::OrdinalIgnoreCase)) {
        return $p.Substring($c.Length + 1)
    }
    return $p.TrimStart('/')
}

function Read-PesterResultFile {
    # One row per test case: RepoFile, TestName, Ran (bool). The file of a case is its
    # file-level suite: the second-level test-suite, whose name is the .Tests.ps1 path
    # (`<test-results>/test-suite[TestSuiteName]/results/test-suite[file]/...`).
    param([Parameter(Mandatory = $true)][string]$File)
    $doc = New-Object System.Xml.XmlDocument
    $doc.Load($File)
    $root = $doc.DocumentElement
    $envNode = $root.SelectSingleNode('environment')
    $cwd = if ($envNode) { $envNode.GetAttribute('cwd') } else { '' }
    $rows = New-Object System.Collections.Generic.List[object]
    foreach ($suite in $root.SelectNodes('test-suite/results/test-suite')) {
        $repoFile = ConvertTo-RepoRelativePath -Path $suite.GetAttribute('name') -Cwd $cwd
        foreach ($case in $suite.SelectNodes('.//test-case')) {
            $ran = ($case.GetAttribute('executed') -eq 'True') -and ($case.GetAttribute('result') -in @('Success', 'Failure'))
            $rows.Add([pscustomobject]@{
                    RepoFile = $repoFile
                    TestName = $case.GetAttribute('name')
                    Ran      = $ran
                })
        }
    }
    return $rows
}

function Read-Exemptions {
    # <file>::<test name> | <reason>. A declaration without a file::name or without a
    # reason is a mistake in the file itself: it would hide nothing and reads like an
    # exemption, so it is an error rather than a silently ignored line.
    param([Parameter(Mandatory = $true)][string]$File)
    $map = @{}
    $problems = New-Object System.Collections.Generic.List[string]
    foreach ($raw in [IO.File]::ReadAllLines($File)) {
        $line = $raw.Trim()
        if (-not $line -or $line.StartsWith('#')) { continue }
        $bar = $line.IndexOf(' | ')
        $sep = $line.IndexOf('::')
        if ($bar -lt 0 -or -not $line.Substring($bar + 3).Trim()) {
            $problems.Add("exemption without a reason (expected '<file>::<test name> | <reason>'): $line")
            continue
        }
        if ($sep -lt 1) {
            $problems.Add("exemption without '<file>::<test name>': $line")
            continue
        }
        $repoFile = $line.Substring(0, $sep).Trim() -replace '\\', '/'
        $testName = $line.Substring($sep + 2, $bar - $sep - 2).Trim()
        $map["$repoFile::$testName"] = $line.Substring($bar + 3).Trim()
    }
    return [pscustomobject]@{ Map = $map; Problems = $problems }
}

$failures = New-Object System.Collections.Generic.List[string]
$warnings = New-Object System.Collections.Generic.List[string]
$needsResults = @{}

$expectedJobs = @(Get-PesterJobIds -File $WorkflowFile)
if ($expectedJobs.Count -eq 0) {
    Write-Host "::error::pester census: no job in $WorkflowFile invokes run-pester-tests.ps1 -- nothing to census, the derivation is broken"
    exit 1
}

# State of the expected jobs when the CI passes its `needs` context. A job that
# did not succeed explains the skipped-everywhere list that follows (everything
# after its stop is unreached, not skipped) and keeps the census red: a failed
# or silent job is never read as "all covered" (review ai-01, 23/12).
if ($NeedsJson) {
    try {
        $needs = $NeedsJson | ConvertFrom-Json
        foreach ($p in $needs.PSObject.Properties) {
            $res = ''
            if ($p.Value -and $p.Value.PSObject.Properties['result']) { $res = [string]$p.Value.result }
            $needsResults[$p.Name] = $res
        }
    }
    catch {
        $failures.Add("needs json unreadable (-NeedsJson): $($_.Exception.Message)")
    }
    if ($failures.Count -eq 0) {
        foreach ($job in $expectedJobs) {
            if (-not $needsResults.ContainsKey($job)) {
                $failures.Add("job '$job' runs Pester but is absent from needs: add it to the pester-census needs list so its result is checked")
            }
            elseif ($needsResults[$job] -ne 'success') {
                $failures.Add("job '$job' ended in $($needsResults[$job]): tests it never reached are listed below as skipped")
            }
        }
    }
}

# test key -> @{ Jobs = @{ job = 'skipped' | 'ran' } }
$tests = @{}
$jobCaseCount = @{}
foreach ($job in $expectedJobs) {
    $dir = Join-Path $ArtifactsDir "pester-results-$job"
    $xmls = @()
    if (Test-Path -LiteralPath $dir -PathType Container) {
        $xmls = @(Get-ChildItem -LiteralPath $dir -Filter '*.xml' -File -Recurse)
    }
    if ($xmls.Count -eq 0) {
        $failures.Add("job '$job' runs Pester but left no NUnit result (artifact pester-results-$job missing or empty under $ArtifactsDir) -- its skipped tests are not visible")
        continue
    }
    $seen = 0
    foreach ($xml in $xmls) {
        try {
            $rows = @(Read-PesterResultFile -File $xml.FullName)
        }
        catch {
            $failures.Add("job '$job': unreadable result file $($xml.FullName): $($_.Exception.Message)")
            continue
        }
        foreach ($row in $rows) {
            $seen++
            $key = "$($row.RepoFile)::$($row.TestName)"
            if (-not $tests.ContainsKey($key)) { $tests[$key] = @{ Jobs = @{} } }
            $outcome = if ($row.Ran) { 'ran' } else { 'skipped' }
            $previous = $tests[$key].Jobs[$job]
            # the same test can be reported twice in a job (a file wired in two steps):
            # having run once in the job is enough, it is not skipped there.
            if ($previous -ne 'ran') { $tests[$key].Jobs[$job] = $outcome }
        }
    }
    if ($seen -eq 0) {
        $failures.Add("job '$job': $($xmls.Count) result file(s) under $dir hold no test case at all")
    }
    $jobCaseCount[$job] = $seen
}

if ($tests.Count -eq 0 -and $failures.Count -eq 0) {
    $failures.Add("no Pester result found under $ArtifactsDir (expected one pester-results-<job> directory per Pester job: $($expectedJobs -join ', '))")
}

$exemptions = Read-Exemptions -File $ExemptionsFile
foreach ($problem in $exemptions.Problems) { $failures.Add("$ExemptionsFile`: $problem") }

$skippedEverywhere = @($tests.Keys | Where-Object {
        $jobs = $tests[$_].Jobs
        $jobs.Count -gt 0 -and @($jobs.Values | Where-Object { $_ -ne 'skipped' }).Count -eq 0
    } | Sort-Object)

$declared = 0
foreach ($key in $skippedEverywhere) {
    if ($exemptions.Map.ContainsKey($key)) {
        $declared++
    }
    else {
        $where = (@($tests[$key].Jobs.Keys | Sort-Object)) -join ', '
        $failures.Add("test skipped in every job that reported it and not declared in $ExemptionsFile`: $key (jobs: $where)")
    }
}
foreach ($key in @($exemptions.Map.Keys | Sort-Object)) {
    if ($skippedEverywhere -notcontains $key) {
        $warnings.Add("declared exemption matches no test skipped everywhere (stale, or the test now runs -- drop the line): $key")
    }
}

foreach ($warning in $warnings) { Write-Host "::warning::pester census: $warning" }
foreach ($failure in $failures) { Write-Host "::error::pester census: $failure" }
$perJob = ($expectedJobs | ForEach-Object { "$_=$($jobCaseCount[$_])" }) -join ' '
$summary = "pester census: $($tests.Count) distinct test(s) in $($expectedJobs.Count) job(s) [$perJob]; $($skippedEverywhere.Count) skipped in every job, $declared declared, $($failures.Count) failure(s)"
Write-Host $summary
if ($failures.Count -gt 0) { exit 1 }
exit 0
