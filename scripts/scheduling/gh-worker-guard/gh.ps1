# gh.ps1 -- PowerShell flavour of the gh shim of the scheduled Worker (#5206).
#
# With gh.ps1 and gh.cmd in the same directory, PowerShell 5.1 and PowerShell 7
# both run gh.ps1 for `gh` (measured 2026-12-09), and cmd.exe runs gh.cmd. The
# script receives the arguments as the caller's engine passed them -- the very
# ones gh.exe would have received, empty arguments included, which a .cmd file
# loses under PowerShell 7 -- and hands EVERY command to gh-worker-guard.ps1, in
# this process. What is refused lives in that script, with the rule that
# refusing is the default. This shim judges nothing itself.
#
#   exit 1     refused, the reason is on stderr
#   otherwise  the real gh ran, with the same arguments, the same input and the
#              same exit code as if it had been called directly
#
# Never put this directory first on PATH by hand: outside the Worker session
# WORKER_GH_REAL is not set and every call is refused.

function Stop-GhShim([string]$Reason) {
    [Console]::Error.WriteLine("gh-worker-guard (#5206): REFUSED -- $Reason")
    exit 1
}

function Invoke-GhGuardDecision {
    # Function scope: the preference stops at the closing brace, so the real gh
    # is not called under it (a native line on stderr would become an error).
    $ErrorActionPreference = 'Stop'
    & $script:guardPath @args
}

# Tells the decision script, through the scope chain, that the arguments it
# receives are the real ones, in this process: it then reads those and not the
# command text of the cmd shim's channel (GH_GUARD_RAW), whatever the session
# holds in it.
$script:GhWorkerGuardInProcess = $true
$script:guardPath = Join-Path $PSScriptRoot 'gh-worker-guard.ps1'
if (-not $env:WORKER_GH_REAL) {
    Stop-GhShim 'WORKER_GH_REAL is not set: this shim has no real gh to call. It only runs inside the scheduled Worker session.'
}
if (-not (Test-Path -LiteralPath $script:guardPath -PathType Leaf)) {
    Stop-GhShim 'the decision script gh-worker-guard.ps1 is missing: the guard cannot judge this command, so it does not run.'
}

# The decision. `exit` in gh-worker-guard.ps1 ends that script only and sets
# $LASTEXITCODE. The code is armed to 1 first: a decision script that dies
# before deciding, or that PowerShell cannot even parse, is a refusal.
$global:LASTEXITCODE = 1
try {
    Invoke-GhGuardDecision @args
}
catch {
    Stop-GhShim "the decision script could not run ($($_.Exception.Message)): refused by default."
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# The real gh. The exit code is armed to 1 again: a native command that cannot
# start leaves the code where it is, and a command that did not run must not
# read as a success. PowerShell 7.3+ may turn a non-zero exit into an error when
# a preference says so; the exit code of gh is the caller's business, not an error.
$real = $env:WORKER_GH_REAL
if (-not (Test-Path -LiteralPath $real -PathType Leaf)) {
    Stop-GhShim "the real gh ($real) does not exist: this shim has nothing to run."
}
$PSNativeCommandUseErrorActionPreference = $false
$global:LASTEXITCODE = 1
# ExpectingInput, not PipelinePosition: measured 2026-12-09, a script called as
# `'x' | & gh.ps1 ...` reports PipelinePosition 1, so that test never fired and
# the piped body was silently dropped. ExpectingInput is True exactly when
# something is piped in, and it consumes nothing.
if ($MyInvocation.ExpectingInput) {
    # PowerShell hands the piped objects to $input; a native command called
    # inside would not see them. They are piped on to the real gh, as PowerShell
    # does for a native command called directly.
    $input | & $real @args
}
else {
    & $real @args
}
exit $LASTEXITCODE
