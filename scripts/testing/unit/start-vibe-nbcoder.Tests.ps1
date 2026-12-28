# start-vibe-nbcoder.ps1 (#5541): one tick of the Vibe notebook producer.
# The real script runs as a child process against a throw-away checkout whose scheduler and
# client driver are stand-ins that print what they were called with. -DryRun keeps the chat
# bridge out of it: nothing listens, nothing is started.

BeforeAll {
    $script:tick = (Resolve-Path "$PSScriptRoot/../../scheduling/start-vibe-nbcoder.ps1").Path
    $script:shell = (Get-Process -Id $PID).Path

    # the task launches the tick with powershell.exe (5.1): on Windows the stand-in tick runs there
    $script:winps = if (Get-Command powershell.exe -ErrorAction SilentlyContinue) { (Get-Command powershell.exe).Source } else { $script:shell }

    # a client that stays silent on its first /usage call: answers the plan on the following one
    $script:silentOnce = @'
import os, sys
marker = sys.argv[0] + '.asked'
if os.path.exists(marker):
    print('answer: Vibe plan: 54% used, resets on 1 Jan 2027.')
else:
    open(marker, 'w').close()
    print('INITIALIZE_FAILED: null')
'@

    # -Driver replaces the stand-in client driver (the test of a plan read twice needs one that counts)
    function New-Checkout([string]$Usage = 'answer: Vibe plan: 54% used, resets on 1 Jan 2027.', [int]$SchedulerExit = 0,
        [switch]$UsageStderr, [switch]$SchedulerStderr, [string]$Driver) {
        $root = Join-Path ([System.IO.Path]::GetTempPath()) ("nbcoder-tick-" + [guid]::NewGuid().ToString('N'))
        $harness = "$root/mcps/internal/servers/sk-agent/harness/nb_coder"
        $null = New-Item -ItemType Directory -Force $harness, "$root/scripts/scheduling", "$root/state", "$root/coursia"
        $sched = @('import sys') + @(if ($SchedulerStderr) { "sys.stderr.write('scheduler warning\n')" }) +
            @("print('SCHED', ' '.join(sys.argv[1:]))", "sys.exit($SchedulerExit)")
        Set-Content "$harness/nb_coder_scheduler.py" $sched
        # not $driver: PowerShell variable names ignore case, and -Driver is a [string] parameter
        $driverLines = @('import sys') + @(if ($UsageStderr) { "sys.stderr.write('usage driver warning\n')" }) + @("print('$Usage')")
        if ($Driver) { Set-Content "$root/scripts/scheduling/vibe-acp-driver.py" $Driver }
        else { Set-Content "$root/scripts/scheduling/vibe-acp-driver.py" $driverLines }
        Set-Content "$root/state/queue.jsonl" '{"issue":1,"notebook":"a-Rust.ipynb"}'
        git init -q "$root/coursia"
        return $root
    }

    # -AcpDriver: the tick's default is the driver beside the script (the real one, once it runs
    # from the checkout); the stand-in stands in its own throw-away checkout
    function Invoke-Tick([string]$Root, [string[]]$More = @(), [string]$Shell = $script:shell) {
        $out = & $Shell -NoProfile -ExecutionPolicy Bypass -File $script:tick -RepoRoot $Root `
            -StateDir "$Root/state" -CoursIA "$Root/coursia" -WorktreeRoot "$Root/wt" -MinFreeGB 0 -Port 1 -DryRun `
            -AcpDriver "$Root/scripts/scheduling/vibe-acp-driver.py" @More 2>&1 | Out-String
        return @{ rc = $LASTEXITCODE; out = $out }
    }

    # a real tick: a stand-in answers /health, so no bridge is started
    function Invoke-RealTick([string]$Root) {
        $out = & $script:shell -NoProfile -ExecutionPolicy Bypass -File $script:tick -RepoRoot $Root `
            -StateDir "$Root/state" -CoursIA "$Root/coursia" -WorktreeRoot "$Root/wt" -MinFreeGB 0 -Port $script:port `
            -AcpDriver "$Root/scripts/scheduling/vibe-acp-driver.py" 2>&1 | Out-String
        return @{ rc = $LASTEXITCODE; out = $out }
    }

    # makes $Root/coursia a clone one commit behind its origin, and returns the two commits
    function New-Clone([string]$Root) {
        $origin = "$Root/origin.git"; $seed = "$Root/seed"; $clone = "$Root/coursia"
        $who = @('-c', 'user.name=test', '-c', 'user.email=test@example.invalid')
        Remove-Item -Recurse -Force $clone
        git init -q --bare $origin
        git -C $origin symbolic-ref HEAD refs/heads/main
        git init -q $seed
        Set-Content "$seed/f.txt" 'one'
        git -C $seed add f.txt
        git -C $seed @who commit -q -m one
        git -C $seed push -q $origin HEAD:refs/heads/main
        git clone -q $origin $clone
        Set-Content "$seed/f.txt" 'two'
        git -C $seed @who commit -q -a -m two
        git -C $seed push -q $origin HEAD:refs/heads/main
        return @{ old = (git -C $clone rev-parse HEAD); new = (git -C $seed rev-parse HEAD) }
    }

    # its own directory, and python -I: nothing lying in the temp folder can shadow a module
    $script:healthDir = Join-Path ([System.IO.Path]::GetTempPath()) ("nbcoder-health-" + [guid]::NewGuid().ToString('N'))
    $null = New-Item -ItemType Directory $script:healthDir
    $server = "$script:healthDir/health.py"
    $portFile = "$script:healthDir/port.txt"
    Set-Content $server @'
import http.server, sys
class Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')
    def log_message(self, *args):
        pass
listener = http.server.HTTPServer(('127.0.0.1', 0), Health)
with open(sys.argv[1], 'w') as out:
    out.write(str(listener.server_port) + '\n')
listener.serve_forever()
'@
    $script:health = Start-Process -FilePath (Get-Command python).Source -ArgumentList '-I', "`"$server`"", "`"$portFile`"" -PassThru
    $waited = [Diagnostics.Stopwatch]::StartNew()
    while (-not ((Get-Content $portFile -Raw -ErrorAction SilentlyContinue) -match '\n') -and $waited.Elapsed.TotalSeconds -lt 30) {
        Start-Sleep -Milliseconds 100
    }
    $script:port = [int](Get-Content $portFile -Raw).Trim()
}

AfterAll {
    if ($script:health) {
        Stop-Process -Id $script:health.Id -Force -ErrorAction SilentlyContinue
        $null = $script:health.WaitForExit(5000)
    }
    if ($script:healthDir) { Remove-Item -Recurse -Force $script:healthDir -ErrorAction SilentlyContinue }
}

Describe 'start-vibe-nbcoder' {
    AfterEach { if ($script:root) { Remove-Item -Recurse -Force $script:root } }

    It 'runs one pass to the PR, with the late claim and an independent verifier' {
        $script:root = New-Checkout
        $r = Invoke-Tick $script:root
        $r.rc | Should -Be 0
        $r.out | Should -Match 'SCHED .*--claim --claim-late --max-stage 5 .*--verifier-agent critic'
        $r.out | Should -Match '--detach-drivers --once'
        $r.out | Should -Not -Match '--stop-file'
        (Get-ChildItem "$($script:root)/state/tick-*.log").Count | Should -Be 1
    }

    It 'holds new launches but still runs the pass when <Case>' -ForEach @(
        @{ Case = 'the STOP file exists'; Usage = 'plan: 10% used'; Stop = $true; More = @(); Why = 'STOP file' }
        @{ Case = 'the plan is nearly spent'; Usage = 'plan: 97% used'; Stop = $false; More = @(); Why = 'plan used at 97 %' }
        @{ Case = 'the plan cannot be read'; Usage = 'no answer'; Stop = $false; More = @('-UsageRetryPauseS', '0'); Why = 'plan usage not readable' }
        @{ Case = 'the disk is short'; Usage = 'plan: 10% used'; Stop = $false; More = @('-MinFreeGB', '99999999'); Why = 'GB free <' }
    ) {
        $script:root = New-Checkout -Usage $Usage
        if ($Stop) { Set-Content "$($script:root)/state/STOP" 'x' }
        $out = & $script:shell -NoProfile -ExecutionPolicy Bypass -File $script:tick -RepoRoot $script:root `
            -StateDir "$($script:root)/state" -CoursIA "$($script:root)/coursia" -WorktreeRoot "$($script:root)/wt" -Port 1 -DryRun `
            -AcpDriver "$($script:root)/scripts/scheduling/vibe-acp-driver.py" `
            @(if ($More) { $More } else { @('-MinFreeGB', '0') }) 2>&1 | Out-String
        $LASTEXITCODE | Should -Be 0
        $out | Should -Match ([regex]::Escape($Why))
        $out | Should -Match 'SCHED .*--stop-file \S*HOLD'
        Test-Path "$($script:root)/state/HOLD" | Should -BeTrue
    }

    It 'is blocked, and runs nothing, without a queue' {
        $script:root = New-Checkout
        Remove-Item "$($script:root)/state/queue.jsonl"
        $r = Invoke-Tick $script:root
        $r.rc | Should -Be 1
        $r.out | Should -Match 'BLOCKED: missing .*queue.jsonl'
        $r.out | Should -Not -Match 'SCHED'
    }

    # the driver named on the command line is a path the tick must find before it asks anything
    It 'is blocked, and runs nothing, without its client driver' {
        $script:root = New-Checkout
        $out = & $script:shell -NoProfile -ExecutionPolicy Bypass -File $script:tick -RepoRoot $script:root `
            -StateDir "$($script:root)/state" -CoursIA "$($script:root)/coursia" -WorktreeRoot "$($script:root)/wt" -MinFreeGB 0 -Port 1 -DryRun `
            -AcpDriver "$($script:root)/gone/vibe-acp-driver.py" 2>&1 | Out-String
        $LASTEXITCODE | Should -Be 1
        $out | Should -Match 'BLOCKED: missing .*vibe-acp-driver.py'
        $out | Should -Not -Match 'SCHED'
    }

    It 'returns the code of the scheduler' {
        $script:root = New-Checkout -SchedulerExit 3
        (Invoke-Tick $script:root).rc | Should -Be 3
    }

    # 28/12, 04:51Z: under Stop, PS 5.1 turns the first stderr line of a redirected native command
    # into a terminating error; the tick died at its /usage call, exit 1 and no line in the log.
    It 'goes on to the pass when the usage driver and the scheduler write on stderr' {
        $script:root = New-Checkout -UsageStderr -SchedulerStderr
        $r = Invoke-Tick $script:root -Shell $script:winps
        $r.rc | Should -Be 0
        $r.out | Should -Match 'plan 54 %'
        $r.out | Should -Match 'scheduler exit 0'
        $r.out | Should -Match 'SCHED .*--claim --claim-late'
        $r.out | Should -Match 'scheduler warning'
        (Get-ChildItem "$($script:root)/state/tick-*.log").Count | Should -Be 1
    }

    It 'names what the usage driver said when the plan cannot be read, its error first' {
        $script:root = New-Checkout -Usage 'no answer' -UsageStderr
        $r = Invoke-Tick $script:root -Shell $script:winps -More @('-UsageRetryPauseS', '0')
        $r.out | Should -Match 'HELD \(plan usage not readable: usage driver warning no answer'
    }

    # 28/12, 07:36Z and 07:51Z: under load the client did not answer /usage in the driver's 120 s
    # twice in a row, and by hand it answered in 19 s. Both ticks held their launches.
    It 'asks for the plan again when the client stays silent once' {
        $script:root = New-Checkout -Driver $script:silentOnce
        $r = Invoke-Tick $script:root -More @('-UsageRetryPauseS', '0')
        $r.rc | Should -Be 0
        $r.out | Should -Match 'usage attempt 1/2 unreadable: INITIALIZE_FAILED: null'
        $r.out | Should -Match 'plan 54 %'
        $r.out | Should -Not -Match '--stop-file'
    }

    It 'holds the launches when the plan is still unreadable on the last attempt' {
        $script:root = New-Checkout -Driver $script:silentOnce
        $r = Invoke-Tick $script:root -More @('-UsageAttempts', '1')
        $r.out | Should -Not -Match 'usage attempt'
        $r.out | Should -Match 'HELD \(plan usage not readable: INITIALIZE_FAILED: null\)'
        $r.out | Should -Match 'SCHED .*--stop-file \S*HOLD'
    }

    # 28/12, 07:36Z, 07:51Z, 08:36Z: three ticks in a row held every launch because the client
    # could not answer, then answered by hand. The plan read last, while it is fresh, keeps the
    # production alive: it is never lower than the true plan, and it is refused near the cap.
    # 09:36Z: the passage that waits for the client ran 17 min and the 09:51Z passage was
    # REFUSED (the task refuses a second instance), so a fresh reading is not asked again.
    It 'does not ask the client again while its last reading is fresh' {
        $script:root = New-Checkout
        (Invoke-Tick $script:root).out | Should -Match 'plan 54 %'
        Set-Content "$($script:root)/scripts/scheduling/vibe-acp-driver.py" @'
import os, sys
open(os.path.join(os.path.dirname(sys.argv[0]), 'asked'), 'w').close()
print('INITIALIZE_FAILED: null')
'@
        $r = Invoke-Tick $script:root -More @('-UsageAttempts', '1')
        $r.out | Should -Match 'plan 54 % \(read 0 min ago, the client was not asked\)'
        $r.out | Should -Not -Match '--stop-file'
        Test-Path "$($script:root)/scripts/scheduling/asked" | Should -BeFalse
    }

    # a reading close to the cap is asked again at once: the gate has to stay sharp there
    It 'asks the client again when the reading comes close to the cap' {
        $script:root = New-Checkout
        (Invoke-Tick $script:root).out | Should -Match 'plan 54 %'
        Set-Content "$($script:root)/scripts/scheduling/vibe-acp-driver.py" @'
import os, sys
open(os.path.join(os.path.dirname(sys.argv[0]), 'asked'), 'w').close()
print('INITIALIZE_FAILED: null')
'@
        $epoch = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - 60
        Set-Content "$($script:root)/state/plan.json" ('{"pct":90,"epoch":' + $epoch + '}')
        $r = Invoke-Tick $script:root -More @('-UsageAttempts', '1')
        $r.out | Should -Match 'plan 90 % \(read \d+ min ago, the client stayed silent\)'
        $r.out | Should -Not -Match '--stop-file'
        Test-Path "$($script:root)/scripts/scheduling/asked" | Should -BeTrue
    }

    # 28/12, 08:45Z: the tick froze every launch because the client could not answer, with the
    # counter at 71 % for a cap of 97 %. A reading is a LOWER BOUND: it stays usable as long as
    # the headroom it leaves covers what the plan may have grown since. A long-read plan FAR
    # below the cap keeps the production alive; the same plan close to the cap still holds it.
    It 'keeps the production alive on a long-read plan far below the cap' {
        $script:root = New-Checkout
        (Invoke-Tick $script:root).out | Should -Match 'plan 54 %'
        $cached = Get-Content "$($script:root)/state/plan.json" -Raw | ConvertFrom-Json
        $cached.epoch = $cached.epoch - (2 * 3600)
        Set-Content "$($script:root)/state/plan.json" ($cached | ConvertTo-Json -Compress)
        Set-Content "$($script:root)/scripts/scheduling/vibe-acp-driver.py" @'
import sys
print('INITIALIZE_FAILED: null')
'@
        $r = Invoke-Tick $script:root -More @('-UsageAttempts', '1')
        $r.out | Should -Match 'plan 54 % \(read \d+ min ago, stale: the launches continue\)'
        $r.out | Should -Not -Match '--stop-file'
    }

    It 'refuses a long-read plan close to the cap' {
        $script:root = New-Checkout
        (Invoke-Tick $script:root).out | Should -Match 'plan 54 %'
        $epoch = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - (2 * 3600)
        Set-Content "$($script:root)/state/plan.json" ('{"pct":95,"epoch":' + $epoch + '}')
        Set-Content "$($script:root)/scripts/scheduling/vibe-acp-driver.py" @'
import sys
print('INITIALIZE_FAILED: null')
'@
        $r = Invoke-Tick $script:root -More @('-UsageAttempts', '1')
        $r.out | Should -Match 'HELD \(plan usage not readable: INITIALIZE_FAILED: null\)'
        $r.out | Should -Match 'SCHED .*--stop-file \S*HOLD'
    }

    # 28/12, 07:28Z: five grains left in one tick, their checkouts together starved the reseal of
    # every grain that finished meanwhile, and three approved builds were lost at 900 s.
    It 'lets one tick launch at most one grain, unless the gap is cancelled' {
        $script:root = New-Checkout
        (Invoke-Tick $script:root).out | Should -Match '--once .*--launch-gap-s 60'
        (Invoke-Tick $script:root -More @('-LaunchGapS', '0')).out | Should -Not -Match '--launch-gap-s'
    }

    It 'leaves one line in the log and exit 1 when the tick itself fails' {
        # a directory where the tick writes the reasons that hold its launches: the write fails
        $script:root = New-Checkout -Usage 'no answer'
        $null = New-Item -ItemType Directory "$($script:root)/state/HOLD"
        $r = Invoke-Tick $script:root -Shell $script:winps -More @('-UsageRetryPauseS', '0')
        $r.rc | Should -Be 1
        $r.out | Should -Match 'TICK FAILED at line \d+: \S'
        $r.out | Should -Not -Match 'SCHED'
        (Get-Content "$($script:root)/state/tick-*.log" -Tail 1) | Should -Match 'TICK FAILED at line \d+: '
    }

    It 'moves a clean CoursIA clone to origin/main before the pass, and keeps its branch' {
        $script:root = New-Checkout
        $c = New-Clone $script:root
        $r = Invoke-RealTick $script:root
        $r.rc | Should -Be 0
        $r.out | Should -Not -Match '--stop-file'
        git -C "$($script:root)/coursia" rev-parse HEAD | Should -Be $c.new
        git -C "$($script:root)/coursia" rev-parse --abbrev-ref HEAD | Should -Be 'HEAD'
        git -C "$($script:root)/coursia" rev-parse main | Should -Be $c.old
    }

    It 'holds new launches and leaves the clone alone when <Case>' -ForEach @(
        @{ Case = 'it has local changes'; Why = 'has local changes' }
        @{ Case = 'origin cannot be fetched'; Why = 'cannot fetch origin/main' }
    ) {
        $script:root = New-Checkout
        $c = New-Clone $script:root
        if ($Case -eq 'it has local changes') { Set-Content "$($script:root)/coursia/f.txt" 'mine' }
        else { Remove-Item -Recurse -Force "$($script:root)/origin.git" }
        $r = Invoke-RealTick $script:root
        $r.rc | Should -Be 0
        $r.out | Should -Match ([regex]::Escape($Why) + ': \S')   # with what git said
        $r.out | Should -Match 'SCHED .*--stop-file \S*HOLD'
        git -C "$($script:root)/coursia" rev-parse HEAD | Should -Be $c.old
    }

    It 'names the untracked file that stops the clone from moving' {
        $script:root = New-Checkout
        $c = New-Clone $script:root
        $seed = "$($script:root)/seed"
        Set-Content "$seed/g.txt" 'theirs'
        git -C $seed add g.txt
        git -C $seed -c user.name=test -c user.email=test@example.invalid commit -q -m three
        git -C $seed push -q "$($script:root)/origin.git" HEAD:refs/heads/main
        Set-Content "$($script:root)/coursia/g.txt" 'mine'
        $r = Invoke-RealTick $script:root
        $r.out | Should -Match 'cannot move to origin/main: .*g\.txt'
        git -C "$($script:root)/coursia" rev-parse HEAD | Should -Be $c.old
        Get-Content "$($script:root)/coursia/g.txt" | Should -Be 'mine'
    }

    It 'moves a clone whose own refspec leaves main out' {
        $script:root = New-Checkout
        $c = New-Clone $script:root
        git -C "$($script:root)/coursia" config remote.origin.fetch '+refs/heads/other:refs/remotes/origin/other'
        (Invoke-RealTick $script:root).rc | Should -Be 0
        git -C "$($script:root)/coursia" rev-parse HEAD | Should -Be $c.new
    }

    It 'holds new launches when the CoursIA path is not a git clone' {
        $script:root = New-Checkout
        Remove-Item -Recurse -Force "$($script:root)/coursia/.git"
        $r = Invoke-Tick $script:root
        $r.out | Should -Match 'the CoursIA clone is not a git clone'
        $r.out | Should -Match 'SCHED .*--stop-file \S*HOLD'
    }

    It 'does not move the clone in a dry run' {
        $script:root = New-Checkout
        $c = New-Clone $script:root
        (Invoke-Tick $script:root).out | Should -Match 'DRY-RUN: the CoursIA clone would be moved'
        git -C "$($script:root)/coursia" rev-parse HEAD | Should -Be $c.old
    }

    It 'reports in a dry run the local changes that would hold the real tick' {
        $script:root = New-Checkout
        $c = New-Clone $script:root
        Set-Content "$($script:root)/coursia/f.txt" 'mine'
        $out = (Invoke-Tick $script:root).out
        $out | Should -Match 'HELD \(the CoursIA clone has local changes: M f\.txt'
        $out | Should -Not -Match 'would be moved'
        git -C "$($script:root)/coursia" rev-parse HEAD | Should -Be $c.old
    }
}
