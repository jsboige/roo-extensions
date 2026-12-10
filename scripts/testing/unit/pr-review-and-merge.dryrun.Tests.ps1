<#
.SYNOPSIS
    Regression coverage for #5281 - the merge guard must not need a terminal.

.DESCRIPTION
    On ai-01 (10/12/2026 07:55Z) `pr-review-and-merge.ps1 -PrNumber 5273 -DryRun`
    ran under Claude Code's non-interactive terminal: tier and CI were read, then
    step 4 died on `InvokeMethodOnNull` because `Read-Host` returned $null at end of
    input and the code called `$response.ToUpper()` unguarded. Nothing was written,
    but a dry-run could not produce a verdict, and the changes-requested branch would
    have called `gh pr comment` without honouring -DryRun.

    Contract asserted here (#5281):
      1. -DryRun renders a readable verdict with no prompt, no simulated answer, and
         NO write of any kind (no comment, no merge) - exit 0.
      2. Without -DryRun, a closed or absent answer refuses explicitly (exit 3) and
         still writes nothing - no affirmative answer is ever invented.
      3. A negative answer posts the changes-requested comment and never merges.
      4. A full "y" run asks for exactly one merge and no comment.

    Method: the script is launched in its own `powershell.exe 5.1` process (it calls
    `exit` at top level, so it cannot run in-process under Pester), with a `gh`
    function stubbed in the driver - PowerShell functions shadow native commands, so
    the stub receives unmangled arguments and logs every invocation. GitHub is thus
    fully simulated and no network or credential is touched.

    Excluded from CI? No - unit suite, child processes only, temp-dir effects.
#>

$script:IsWindowsHost = ($env:OS -eq 'Windows_NT')

Describe 'Merge guard dry-run without stdin (#5281)' -Skip:(-not $script:IsWindowsHost) {
    BeforeAll {
        $script:RepoRoot = (Resolve-Path "$PSScriptRoot\..\..\..").Path
        $script:GuardPath = Join-Path $script:RepoRoot 'scripts\github\pr-review-and-merge.ps1'
        $script:HostExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        @($script:GuardPath, $script:HostExe) | ForEach-Object { $_ | Should -Exist }

        # Fixture: a trivial, open, green PR of the parent repo (LOC 5, docs title).
        $script:FixturePath = Join-Path $TestDrive 'pr-999.json'
        @'
{
  "number": 999, "state": "open", "merged": false,
  "title": "docs(readme): note de test",
  "body": "fixture", "login": "someone",
  "additions": 4, "deletions": 1, "mergeable": "MERGEABLE",
  "head_ref": "wt/fixture", "base_ref": "main", "head_sha": "abc1234",
  "labels": [],
  "files": [ { "path": "README.md", "additions": 4, "deletions": 1 } ],
  "reviews": [ { "state": "APPROVED" } ],
  "check_runs": [ { "name": "build-and-test", "status": "completed", "conclusion": "success" } ]
}
'@ | Set-Content -LiteralPath $script:FixturePath -Encoding UTF8

        # Driver: stub `gh` (function beats native command), log every call, splat the
        # requested args into the real guard. The guard's top-level `exit` ends the child.
        $script:DriverPath = Join-Path $TestDrive 'driver.ps1'
        @'
param(
    [Parameter(Mandatory)][string]$Fixture,
    [Parameter(Mandatory)][string]$GhLog,
    [Parameter(Mandatory)][string]$GuardPath,
    [Parameter(Mandatory)][string]$PrNumber,
    [Parameter(Mandatory)][string]$Mode
)

function global:gh {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$A)
    Add-Content -LiteralPath $GhLog -Value ($A -join '|') -Encoding UTF8
    $global:LASTEXITCODE = 0
    if ($A.Count -ge 1 -and $A[0] -eq 'api') {
        $url = ($A | Where-Object { $_ -match '^"?repos/' } | Select-Object -First 1) -replace '"', ''
        $fx = Get-Content -Raw -LiteralPath $Fixture -Encoding UTF8 | ConvertFrom-Json
        if ($url -match '/files(\?|$)') {
            $fx.files | ForEach-Object { [pscustomobject]@{ path = $_.path; additions = $_.additions; deletions = $_.deletions } | ConvertTo-Json -Compress }
            return
        }
        if ($url -match '/reviews(\?|$)') {
            $fx.reviews | ForEach-Object { [pscustomobject]@{ state = $_.state } | ConvertTo-Json -Compress }
            return
        }
        if ($url -match '/check-runs(\?|$)') {
            $fx.check_runs | ForEach-Object { [pscustomobject]@{ name = $_.name; status = $_.status; conclusion = $_.conclusion } | ConvertTo-Json -Compress }
            return
        }
        if ($url -match '/pulls/\d+$') {
            [pscustomobject]@{
                number = $fx.number; state = $fx.state; merged = $fx.merged; title = $fx.title
                body = $fx.body; login = $fx.login; additions = $fx.additions; deletions = $fx.deletions
                mergeable = $fx.mergeable; head_ref = $fx.head_ref; base_ref = $fx.base_ref
                head_sha = $fx.head_sha; labels = @($fx.labels)
            } | ConvertTo-Json -Compress
            return
        }
        return
    }
    if ($A.Count -ge 2 -and $A[0] -eq 'pr' -and $A[1] -eq 'diff') { 'diff --git a/README.md b/README.md'; return }
    return
}

$guardArgs = @{ PrNumber = [int]$PrNumber }
if ($Mode -eq 'dry') { $guardArgs['DryRun'] = $true }
& $GuardPath @guardArgs
# `exit` inside a called script only ends THAT script (measured, 5.1) : the guard's
# exit code arrives here as $LASTEXITCODE and must be propagated to the process.
exit $LASTEXITCODE
'@ | Set-Content -LiteralPath $script:DriverPath -Encoding UTF8

        # Runs the driver in a child 5.1 process; stdin comes from a file so that an
        # empty file is a TRUE end-of-input (what Claude Code's terminal gives).
        function Invoke-GuardRun {
            param([string]$Mode, [string]$StdinText, [int]$TimeoutMs = 120000)

            $tag = [guid]::NewGuid().ToString('N')
            $inFile = Join-Path $TestDrive "stdin-$tag.txt"
            $outFile = Join-Path $TestDrive "out-$tag.txt"
            $errFile = Join-Path $TestDrive "err-$tag.txt"
            $logFile = Join-Path $TestDrive "gh-$tag.log"
            [System.IO.File]::WriteAllText($inFile, $StdinText, (New-Object System.Text.UTF8Encoding($false)))
            [System.IO.File]::WriteAllText($logFile, '', (New-Object System.Text.UTF8Encoding($false)))

            $savedComputer = $env:COMPUTERNAME
            $env:COMPUTERNAME = 'MYIA-AI-01'   # opus tier: the gate is not what is under test
            try {
                $proc = Start-Process -FilePath $script:HostExe -WindowStyle Hidden -PassThru `
                    -ArgumentList @(
                        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $script:DriverPath + '"'),
                        '-Fixture', ('"' + $script:FixturePath + '"'), '-GhLog', ('"' + $logFile + '"'),
                        '-GuardPath', ('"' + $script:GuardPath + '"'), '-PrNumber', '999', '-Mode', $Mode
                    ) `
                    -RedirectStandardInput $inFile -RedirectStandardOutput $outFile -RedirectStandardError $errFile
                if (-not $proc.WaitForExit($TimeoutMs)) {
                    try { $proc.Kill() } catch { }
                    throw "merge guard hung for $TimeoutMs ms in mode '$Mode' - a prompt with no input must never block"
                }
            } finally {
                $env:COMPUTERNAME = $savedComputer
            }

            $calls = @(Get-Content -LiteralPath $logFile -ErrorAction SilentlyContinue | Where-Object { $_ })
            [pscustomobject]@{
                ExitCode = $proc.ExitCode
                Output   = ((Get-Content -LiteralPath $outFile -Raw -ErrorAction SilentlyContinue) + "`n" + (Get-Content -LiteralPath $errFile -Raw -ErrorAction SilentlyContinue))
                Calls    = $calls
                Comments = @($calls | Where-Object { $_ -match '^pr\|comment\|' })
                Merges   = @($calls | Where-Object { $_ -match '^pr\|merge\|' })
            }
        }
    }

    It 'dry-run renders a verdict with no prompt and no write' {
        $r = Invoke-GuardRun -Mode 'dry' -StdinText ''

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match 'VERDICT \(dry-run\)'
        $r.Output | Should -Match 'non effectue'
        $r.Output | Should -Match 'aucune ecriture'
        $r.Output | Should -Not -Match 'InvokeMethodOnNull'
        # The checklist is never prompted in a dry-run: no answer was simulated.
        $r.Output | Should -Not -Match 'press Y to approve'
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
        # The measured conditions were really read (stub was exercised, not bypassed).
        @($r.Calls | Where-Object { $_ -match '/check-runs' }).Count | Should -BeGreaterThan 0
    }

    It 'closed input without -DryRun refuses explicitly and writes nothing' {
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ''

        $r.ExitCode | Should -Be 3
        $r.Output | Should -Match '\[REFUSED\]'
        $r.Output | Should -Match 'entree fermee ou absente'
        $r.Output | Should -Not -Match 'InvokeMethodOnNull'
        $r.Merges.Count | Should -Be 0
        $r.Comments.Count | Should -Be 0
    }

    It 'a negative answer posts the changes-requested comment and never merges' {
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("n`r`n" * 8)

        $r.ExitCode | Should -Be 1
        $r.Output | Should -Match 'Review failed'
        $r.Output | Should -Not -Match 'InvokeMethodOnNull'
        $r.Comments.Count | Should -Be 1
        ($r.Comments -join "`n") | Should -Match 'Changes Requested'
        $r.Merges.Count | Should -Be 0
    }

    It 'a full approval asks for exactly one merge and no comment' {
        $r = Invoke-GuardRun -Mode 'apply' -StdinText ("y`r`n" * 8)

        $r.ExitCode | Should -Be 0
        $r.Output | Should -Match 'Review Complete'
        $r.Merges.Count | Should -Be 1
        ($r.Merges -join "`n") | Should -Match '--squash'
        $r.Comments.Count | Should -Be 0
    }
}
