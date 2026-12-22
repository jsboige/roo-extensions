# gh-as.Tests.ps1 - Pester 5 : contrat des enveloppes d'identite epinglee (#5533).
#
# Les deux organes (scripts/github/gh-as.sh et scripts/github/gh-as.ps1) remplacent
# `gh auth switch` : une commande, un compte, un jeton dans l'environnement du seul
# processus gh. Ce que ces tests epinglent, avec un faux `gh` sur PATH :
#   1. heureux : `gh auth token --user alice` (GH_TOKEN ABSENT de l'environnement),
#      `gh api user --jq .login` (identite assertee, GH_TOKEN = jeton d'alice),
#      puis la commande avec GH_TOKEN = jeton d'alice ; la trace est sur stderr
#      seulement, stdout reste celui de gh ;
#   2. le jeton ne fuit ni dans stdout, ni dans stderr, ni dans calls.log ;
#   3. refus : `gh auth ...` -> 64 avant tout appel ; compte sans credential -> 2 ;
#      identite non assertable ou differente -> 3 ; gh absent -> 127 ; usage -> 64 ;
#      rien n'est execute (calls.log le prouve) ;
#   4. le code de sortie de gh est propage ; les arguments (espaces compris) arrivent
#      intacts ;
#   5. l'environnement de l'appelant est restaure (GH_TOKEN/GITHUB_TOKEN) et la
#      lecture du credential stocke voit GH_TOKEN vide meme si l'appelant en a un ;
#   6. aucun `gh auth switch`/`login` n'est jamais appele (le shim le journalise
#      FORBIDDEN et sort 99).
#
# Le faux gh journalise `gh_token_env=set|unset` (jamais la valeur du jeton).
# Accounts : alice -> alice ; eve -> le jeton d'eve resout vers `mallory` (mismatch) ;
# dud -> jeton que /user refuse (identite non assertable) ; ghost -> aucun credential.
#
# Portabilite : tourne sur powershell.exe 5.1 (sieges Windows) et pwsh/ubuntu (CI,
# job unit-pester). Le faux gh est un gh.ps1 sous Windows (resolu avant tout .exe,
# #5211) et un script sh executable sous POSIX. La jambe bash saute proprement si
# aucun bash n'est trouve.
#
# Execution : powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/testing/run-pester-tests.ps1 -Path scripts/testing/unit/gh-as.Tests.ps1

BeforeDiscovery {
    $onWindows = ($PSVersionTable.PSEdition -eq 'Desktop') -or ($PSVersionTable.Platform -eq 'Win32NT')
    $candidates = @()
    if ($onWindows) {
        $gitCmd = Get-Command git -ErrorAction SilentlyContinue
        if ($gitCmd) {
            $gitRoot = Split-Path (Split-Path $gitCmd.Source -Parent) -Parent
            $candidates += (Join-Path $gitRoot 'bin/bash.exe')
        }
        if ($env:ProgramFiles) {
            $candidates += (Join-Path $env:ProgramFiles 'Git/bin/bash.exe')
            $candidates += (Join-Path $env:ProgramFiles 'Git/usr/bin/bash.exe')
        }
    }
    else {
        $candidates += '/usr/bin/bash'
        $candidates += '/bin/bash'
        $g = Get-Command bash -ErrorAction SilentlyContinue
        if ($g) { $candidates += $g.Source }
    }
    $found = $candidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
    # Evalue a la DECOUVERTE : -Skip lit la valeur avant tout BeforeAll.
    $haveBash = [bool]$found
}

BeforeAll {
    $script:RepoRoot = (git -C "$PSScriptRoot/../../.." rev-parse --show-toplevel).Trim()
    $script:GhAsPs1 = Join-Path $script:RepoRoot 'scripts/github/gh-as.ps1'
    $script:GhAsSh = Join-Path $script:RepoRoot 'scripts/github/gh-as.sh'
    $script:HostIsWindows = ($PSVersionTable.PSEdition -eq 'Desktop') -or ($PSVersionTable.Platform -eq 'Win32NT')

    # L'hote courant : powershell.exe 5.1 (siege Windows) ou pwsh (pwsh 7 / CI).
    if ($PSVersionTable.PSEdition -eq 'Desktop') {
        $script:HostExe = Join-Path $PSHOME 'powershell.exe'
    }
    else {
        $script:HostExe = (Get-Process -Id $PID).Path
        if (-not $script:HostExe) {
            if ($script:HostIsWindows) { $script:HostExe = Join-Path $PSHOME 'pwsh.exe' }
            else { $script:HostExe = Join-Path $PSHOME 'pwsh' }
        }
    }

    # Bash (Git Bash sous Windows) pour la jambe sh : meme decouverte qu'en BeforeDiscovery.
    $candidates = @()
    if ($script:HostIsWindows) {
        $gitCmd = Get-Command git -ErrorAction SilentlyContinue
        if ($gitCmd) {
            $gitRoot = Split-Path (Split-Path $gitCmd.Source -Parent) -Parent
            $candidates += (Join-Path $gitRoot 'bin/bash.exe')
        }
        if ($env:ProgramFiles) {
            $candidates += (Join-Path $env:ProgramFiles 'Git/bin/bash.exe')
            $candidates += (Join-Path $env:ProgramFiles 'Git/usr/bin/bash.exe')
        }
    }
    else {
        $candidates += '/usr/bin/bash'
        $g = Get-Command bash -ErrorAction SilentlyContinue
        if ($g) { $candidates += $g.Source }
    }
    $script:BashExe = $candidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1

    $script:Tokens = @('tok_alice_FAKE_0001', 'tok_bob_FAKE_0002', 'tok_eve_FAKE_0003', 'tok_dud_FAKE_0004', 'tok_bot_FAKE_0005')
    $script:AccountsText = @(
        'alice|tok_alice_FAKE_0001|alice'
        'bob|tok_bob_FAKE_0002|bob'
        'eve|tok_eve_FAKE_0003|mallory'
        'dud|tok_dud_FAKE_0004|'
        'coursia-lane[bot]|tok_bot_FAKE_0005|coursia-lane[bot]'
    ) -join "`n"
    $script:CreatedDirs = @()

    # Faux gh : repond a `auth token --user`, `api user --jq .login`, et sert tout
    # le reste (OUT token=... args=...). `fail ...` sort 7. Tout `auth <autre>` est
    # journalise FORBIDDEN et sort 99 : aucun organe ne doit jamais y arriver.
    function New-FakeBin {
        param([Parameter(Mandatory)][ValidateSet('ps1', 'sh')][string]$Kind)
        $dir = Join-Path ([IO.Path]::GetTempPath()) ('gh-as-test-' + [Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        $script:CreatedDirs += $dir
        [IO.File]::WriteAllText((Join-Path $dir 'accounts.txt'), $script:AccountsText + "`n", [Text.Encoding]::ASCII)
        if ($Kind -eq 'ps1') {
            $shim = @'
$ErrorActionPreference = 'Continue'
$dir = $PSScriptRoot
$log = Join-Path $dir 'calls.log'
function Add-Log([string]$line) { [IO.File]::AppendAllText($log, $line + "`n") }
$accounts = @{}
foreach ($line in Get-Content -LiteralPath (Join-Path $dir 'accounts.txt')) {
    if (-not $line) { continue }
    $p = $line.Split('|')
    if ($p.Count -ge 3) { $accounts[$p[0]] = @{ token = $p[1]; login = $p[2] } }
}
$argv = @($args | ForEach-Object { "$_" })
$envState = if ([string]::IsNullOrEmpty($env:GH_TOKEN)) { 'unset' } else { 'set' }
$githubEnvState = if ([string]::IsNullOrEmpty($env:GITHUB_TOKEN)) { 'unset' } else { 'set' }
function Get-Login([string]$tok) {
    if (-not $tok) { return '' }
    foreach ($k in @($accounts.Keys)) { if ($accounts[$k].token -eq $tok) { return [string]$accounts[$k].login } }
    return ''
}
function Find-Account([string]$name) {
    foreach ($k in @($accounts.Keys)) { if ($k -ieq $name) { return $accounts[$k] } }
    return $null
}
if ($argv.Count -ge 2 -and $argv[0] -eq 'auth' -and $argv[1] -eq 'token') {
    $user = ''
    for ($i = 2; $i -lt $argv.Count - 1; $i++) { if ($argv[$i] -eq '--user') { $user = $argv[$i + 1] } }
    Add-Log "CALL auth-token user=$user gh_token_env=$envState"
    $acct = Find-Account $user
    if (-not $acct) { [Console]::Error.WriteLine("no oauth token found for account $user"); exit 1 }
    Write-Output $acct.token
    exit 0
}
if ($argv.Count -ge 1 -and $argv[0] -eq 'auth') {
    Add-Log ('FORBIDDEN ' + ($argv -join ' '))
    exit 99
}
if ($argv.Count -ge 2 -and $argv[0] -eq 'api' -and $argv[1] -eq 'user') {
    $login = Get-Login $env:GH_TOKEN
    Add-Log "CALL api-user gh_token_env=$envState"
    if (-not $login) { [Console]::Error.WriteLine('gh: Bad credentials (HTTP 401)'); exit 1 }
    Write-Output $login
    exit 0
}
$login = Get-Login $env:GH_TOKEN
if (-not $login) { $login = 'none' }
$joined = $argv -join '|'
Add-Log "CALL exec gh_token=$envState github_token_env=$githubEnvState login=$login args=$joined"
Write-Output "OUT token=$login args=$joined"
if ($argv.Count -ge 1 -and $argv[0] -eq 'fail') { exit 7 }
exit 0
'@
            [IO.File]::WriteAllText((Join-Path $dir 'gh.ps1'), $shim, [Text.UTF8Encoding]::new($false))
        }
        else {
            $template = @'
#!/bin/sh
# faux gh pour gh-as.Tests.ps1 : journalise les appels (jamais un jeton) et repond
# selon accounts.txt (name|token|login). login vide = jeton refuse par /user.
DIR='__DIR__'
LOG="$DIR/calls.log"
ACCOUNTS="$DIR/accounts.txt"
envstate=unset
if [ -n "${GH_TOKEN:-}" ]; then envstate=set; fi
githubenv=unset
if [ -n "${GITHUB_TOKEN:-}" ]; then githubenv=set; fi
login_of_token() {
    [ -n "$1" ] || return 0
    while IFS='|' read -r name tok login; do
        if [ "$tok" = "$1" ]; then printf '%s' "$login"; return 0; fi
    done < "$ACCOUNTS"
    return 0
}
if [ "$#" -ge 2 ] && [ "$1" = "auth" ] && [ "$2" = "token" ]; then
    user=""
    shift 2
    while [ "$#" -ge 1 ]; do
        if [ "$1" = "--user" ] && [ "$#" -ge 2 ]; then user="$2"; shift 2; continue; fi
        shift
    done
    printf 'CALL auth-token user=%s gh_token_env=%s\n' "$user" "$envstate" >> "$LOG"
    tok=""
    user_lc=$(printf '%s' "$user" | tr 'A-Z' 'a-z')
    while IFS='|' read -r name t l; do
        name_lc=$(printf '%s' "$name" | tr 'A-Z' 'a-z')
        if [ "$name_lc" = "$user_lc" ]; then tok="$t"; fi
    done < "$ACCOUNTS"
    if [ -z "$tok" ]; then echo "no oauth token found for account $user" >&2; exit 1; fi
    printf '%s\n' "$tok"
    exit 0
fi
if [ "$#" -ge 1 ] && [ "$1" = "auth" ]; then
    printf 'FORBIDDEN %s\n' "$*" >> "$LOG"
    exit 99
fi
if [ "$#" -ge 2 ] && [ "$1" = "api" ] && [ "$2" = "user" ]; then
    login=$(login_of_token "${GH_TOKEN:-}")
    printf 'CALL api-user gh_token_env=%s\n' "$envstate" >> "$LOG"
    if [ -z "$login" ]; then echo 'gh: Bad credentials (HTTP 401)' >&2; exit 1; fi
    printf '%s\n' "$login"
    exit 0
fi
login=$(login_of_token "${GH_TOKEN:-}")
if [ -z "$login" ]; then login=none; fi
joined=$(IFS='|'; printf '%s' "$*")
printf 'CALL exec gh_token=%s github_token_env=%s login=%s args=%s\n' "$envstate" "$githubenv" "$login" "$joined" >> "$LOG"
printf 'OUT token=%s args=%s\n' "$login" "$joined"
if [ "$#" -ge 1 ] && [ "$1" = "fail" ]; then exit 7; fi
exit 0
'@
            $posixDir = ($dir -replace '\\', '/')
            $ghPath = Join-Path $dir 'gh'
            $body = ($template.Replace('__DIR__', $posixDir) -replace "`r`n", "`n").TrimEnd("`n") + "`n"
            [IO.File]::WriteAllText($ghPath, $body, [Text.Encoding]::ASCII)
            if ($script:HostIsWindows) { & $script:BashExe -c "chmod +x '$posixDir/gh'" }
            else { & chmod +x $ghPath }
        }
        return [pscustomobject]@{ Dir = $dir; Log = (Join-Path $dir 'calls.log') }
    }

    function Get-ShimPath([string]$Dir) {
        return "$Dir$([IO.Path]::PathSeparator)$env:PATH"
    }

    function Invoke-WithPath {
        param([string]$PathValue, [scriptblock]$Body)
        $saved = $env:PATH
        try {
            $env:PATH = $PathValue
            & $Body
        }
        finally { $env:PATH = $saved }
    }

    function Get-CallLog([string]$LogPath) {
        if (-not (Test-Path -LiteralPath $LogPath)) { return '' }
        return (Get-Content -LiteralPath $LogPath -Raw)
    }

    # EAP Continue local : sous 5.1 EAP=Stop, le stderr d'un natif redirige est
    # TERMINANT (#3731) - les refus ecrivent sur stderr, ce n'est pas une panne du test.
    function Invoke-GhAsPs1 {
        param([string]$Account = '', [string[]]$GhArgs = @(), [switch]$NoAccount)
        $ErrorActionPreference = 'Continue'
        $all = @('-NoProfile', '-File', $script:GhAsPs1)
        if (-not $NoAccount) { $all += @('-Account', $Account) }
        if ($GhArgs.Count -gt 0) { $all += $GhArgs }
        $lines = @(& $script:HostExe @all 2>&1 | ForEach-Object { "$_" })
        $code = $LASTEXITCODE
        return [pscustomobject]@{ Code = $code; Out = ($lines -join "`n") }
    }

    function Invoke-GhAsPs1Split {
        param([string]$Account, [string[]]$GhArgs = @(), [string]$ErrFile)
        $ErrorActionPreference = 'Continue'
        $all = @('-NoProfile', '-File', $script:GhAsPs1, '-Account', $Account) + $GhArgs
        $stdout = @(& $script:HostExe @all 2> $ErrFile | ForEach-Object { "$_" })
        $code = $LASTEXITCODE
        $stderr = ''
        if (Test-Path -LiteralPath $ErrFile) { $stderr = Get-Content -LiteralPath $ErrFile -Raw }
        return [pscustomobject]@{ Code = $code; Stdout = ($stdout -join "`n"); Stderr = "$stderr" }
    }

    function Invoke-GhAsSh {
        param([string]$Account = '', [string[]]$GhArgs = @())
        $ErrorActionPreference = 'Continue'
        $all = @($script:GhAsSh -replace '\\', '/')
        if ($Account) { $all += $Account }
        if ($GhArgs.Count -gt 0) { $all += $GhArgs }
        $lines = @(& $script:BashExe @all 2>&1 | ForEach-Object { "$_" })
        $code = $LASTEXITCODE
        return [pscustomobject]@{ Code = $code; Out = ($lines -join "`n") }
    }

    function Invoke-GhAsShSplit {
        param([string]$Account, [string[]]$GhArgs = @(), [string]$ErrFile)
        $ErrorActionPreference = 'Continue'
        $all = @(($script:GhAsSh -replace '\\', '/'), $Account) + $GhArgs
        $stdout = @(& $script:BashExe @all 2> $ErrFile | ForEach-Object { "$_" })
        $code = $LASTEXITCODE
        $stderr = ''
        if (Test-Path -LiteralPath $ErrFile) { $stderr = Get-Content -LiteralPath $ErrFile -Raw }
        return [pscustomobject]@{ Code = $code; Stdout = ($stdout -join "`n"); Stderr = "$stderr" }
    }

    function Invoke-ChildScript {
        param([string]$ScriptPath, [string[]]$MoreArgs = @())
        $ErrorActionPreference = 'Continue'
        $all = @('-NoProfile', '-File', $ScriptPath) + $MoreArgs
        $lines = @(& $script:HostExe @all 2>&1 | ForEach-Object { "$_" })
        $code = $LASTEXITCODE
        return [pscustomobject]@{ Code = $code; Out = ($lines -join "`n") }
    }

    function Invoke-BashScript {
        param([string]$ScriptPath, [string[]]$MoreArgs = @())
        $ErrorActionPreference = 'Continue'
        $all = @(($ScriptPath -replace '\\', '/')) + $MoreArgs
        $lines = @(& $script:BashExe @all 2>&1 | ForEach-Object { "$_" })
        $code = $LASTEXITCODE
        return [pscustomobject]@{ Code = $code; Out = ($lines -join "`n") }
    }

    function Assert-NoLeak {
        param([string]$Text, [string]$LogPath)
        foreach ($t in $script:Tokens) {
            $Text | Should -Not -Match ([regex]::Escape($t))
            $logText = Get-CallLog $LogPath
            $logText | Should -Not -Match ([regex]::Escape($t))
        }
    }
}

AfterAll {
    foreach ($d in @($script:CreatedDirs)) {
        if ($d -and (Test-Path -LiteralPath $d) -and (Split-Path $d -Leaf).StartsWith('gh-as-test-')) {
            Remove-Item -LiteralPath $d -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

Describe 'gh-as.ps1 - PowerShell wrapper' {
    BeforeEach { $bin = New-FakeBin -Kind 'ps1' }

    It 'happy path: stored token read with GH_TOKEN absent, identity asserted, command run under alice token, trace on stderr only' {
        $err = Join-Path $bin.Dir 'stderr.txt'
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsPs1Split -Account 'alice' -GhArgs @('pr', 'view', '5606') -ErrFile $err }
        $r.Code | Should -Be 0
        $r.Stdout | Should -Match 'OUT token=alice args=pr\|view\|5606'
        $r.Stdout | Should -Not -Match '\[gh-as\]'
        $r.Stderr | Should -Match '\[gh-as\] gh pr as alice \(identity asserted by GET /user'
        $lines = @(Get-Content -LiteralPath $bin.Log)
        $lines.Count | Should -Be 3
        $lines[0] | Should -BeExactly 'CALL auth-token user=alice gh_token_env=unset'
        $lines[1] | Should -BeExactly 'CALL api-user gh_token_env=set'
        $lines[2] | Should -BeExactly 'CALL exec gh_token=set github_token_env=unset login=alice args=pr|view|5606'
        Assert-NoLeak -Text ($r.Stdout + "`n" + $r.Stderr) -LogPath $bin.Log
    }

    It 'arguments with spaces reach gh as one argument' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsPs1 -Account 'alice' -GhArgs @('pr', 'comment', '1', '--body', 'hello world') }
        $r.Code | Should -Be 0
        $r.Out | Should -Match 'OUT token=alice args=pr\|comment\|1\|--body\|hello world'
        (Get-CallLog $bin.Log) | Should -Match 'CALL exec gh_token=set github_token_env=unset login=alice args=pr\|comment\|1\|--body\|hello world'
    }

    It 'propagates gh exit code (7) after the trace and the identity assertion' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsPs1 -Account 'alice' -GhArgs @('fail', '7') }
        $r.Code | Should -Be 7
        $r.Out | Should -Match 'OUT token=alice args=fail\|7'
        $r.Out | Should -Match '\[gh-as\] gh fail as alice'
        (Get-CallLog $bin.Log) | Should -Match 'CALL exec gh_token=set github_token_env=unset login=alice args=fail\|7'
    }

    It 'refuses the auth subcommand with 64 before any gh call, never serving a token' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsPs1 -Account 'alice' -GhArgs @('auth', 'switch', '--user', 'bob') }
        $r.Code | Should -Be 64
        $r.Out | Should -Match 'does not go through gh-as'
        Test-Path -LiteralPath $bin.Log | Should -BeFalse
        $r2 = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsPs1 -Account 'alice' -GhArgs @('auth', 'token', '--user', 'bob') }
        $r2.Code | Should -Be 64
        Test-Path -LiteralPath $bin.Log | Should -BeFalse
        $r2.Out | Should -Not -Match 'tok_'
    }

    It 'refuses auth behind leading global options with 64 before any gh call' {
        foreach ($g in @(
            @('--hostname', 'github.com', 'auth', 'status'),
            @('--hostname=github.com', 'auth', 'token', '--user', 'bob'),
            @('-R', 'x', 'auth', 'status'),
            @('--repo', 'x', 'auth', 'login')
        )) {
            $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsPs1 -Account 'alice' -GhArgs $g }
            $r.Code | Should -Be 64
            $r.Out | Should -Match 'does not go through gh-as'
        }
        Test-Path -LiteralPath $bin.Log | Should -BeFalse
    }

    It 'passes leading global options through to gh for a non-auth command' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsPs1 -Account 'alice' -GhArgs @('--hostname', 'github.com', 'pr', 'view', '1') }
        $r.Code | Should -Be 0
        $r.Out | Should -Match 'OUT token=alice args=--hostname\|github.com\|pr\|view\|1'
        $r.Out | Should -Match '\[gh-as\] gh pr as alice'
    }

    It 'rejects an account name outside the GitHub login alphabet with 64 before any gh call' {
        foreach ($bad in @('alice bob', '$(id)', 'alice;id')) {
            $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsPs1 -Account $bad -GhArgs @('pr', 'view', '1') }
            $r.Code | Should -Be 64
            $r.Out | Should -Match 'not a GitHub login'
        }
        Test-Path -LiteralPath $bin.Log | Should -BeFalse
    }

    It 'accepts the [bot] suffix in an account name' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsPs1 -Account 'coursia-lane[bot]' -GhArgs @('pr', 'view', '1') }
        $r.Code | Should -Be 0
        $r.Out | Should -Match 'OUT token=coursia-lane\[bot\] args=pr\|view\|1'
        (Get-CallLog $bin.Log) | Should -Match 'CALL exec gh_token=set github_token_env=unset login=coursia-lane\[bot\] args=pr\|view\|1'
    }

    It 'no stored credential: exit 2, nothing run beyond the token read' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsPs1 -Account 'ghost' -GhArgs @('pr', 'view', '1') }
        $r.Code | Should -Be 2
        $r.Out | Should -Match "no stored credential for account 'ghost'"
        $lines = @(Get-Content -LiteralPath $bin.Log)
        $lines.Count | Should -Be 1
        $lines[0] | Should -BeExactly 'CALL auth-token user=ghost gh_token_env=unset'
        (Get-CallLog $bin.Log) | Should -Not -Match 'CALL exec'
    }

    It 'token resolving to another login: exit 3, no command run' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsPs1 -Account 'eve' -GhArgs @('pr', 'view', '1') }
        $r.Code | Should -Be 3
        $r.Out | Should -Match "the stored token of 'eve' resolves to 'mallory'"
        $lines = @(Get-Content -LiteralPath $bin.Log)
        $lines.Count | Should -Be 2
        (Get-CallLog $bin.Log) | Should -Not -Match 'CALL exec'
        Assert-NoLeak -Text $r.Out -LogPath $bin.Log
    }

    It 'identity that cannot be asserted: exit 3, no command run' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsPs1 -Account 'dud' -GhArgs @('pr', 'view', '1') }
        $r.Code | Should -Be 3
        $r.Out | Should -Match "the identity of account 'dud' could not be asserted"
        (Get-CallLog $bin.Log) | Should -Not -Match 'CALL exec'
    }

    It 'gh not found on PATH: exit 127' {
        $r = Invoke-WithPath $PSHOME { Invoke-GhAsPs1 -Account 'alice' -GhArgs @('pr', 'view', '1') }
        $r.Code | Should -Be 127
        $r.Out | Should -Match 'gh not found on PATH'
    }

    It 'missing account or missing command: usage, exit 64, no gh call' {
        $r = Invoke-GhAsPs1 -NoAccount -GhArgs @()
        $r.Code | Should -Be 64
        $r.Out | Should -Match 'usage: gh-as\.ps1'
        $r2 = Invoke-GhAsPs1 -Account 'alice' -GhArgs @()
        $r2.Code | Should -Be 64
        $r2.Out | Should -Match 'usage: gh-as\.ps1'
        Test-Path -LiteralPath $bin.Log | Should -BeFalse
    }

    It 'restores the caller environment and clears GH_TOKEN around the stored-token read' {
        $driverTemplate = @'
$env:GH_TOKEN = 'CALLER_SENTINEL_GH'
$env:GITHUB_TOKEN = 'CALLER_SENTINEL_GITHUB'
& '__GHAS__' -Account alice pr view 5606
$code = $LASTEXITCODE
Write-Output ("DRIVER_CODE=" + $code)
Write-Output ("DRIVER_GH_TOKEN=" + $env:GH_TOKEN)
Write-Output ("DRIVER_GITHUB_TOKEN=" + $env:GITHUB_TOKEN)
'@
        $driver = $driverTemplate.Replace('__GHAS__', $script:GhAsPs1.Replace("'", "''"))
        $driverPath = Join-Path $bin.Dir 'driver.ps1'
        [IO.File]::WriteAllText($driverPath, $driver, [Text.UTF8Encoding]::new($false))
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-ChildScript -ScriptPath $driverPath }
        $r.Out | Should -Match 'DRIVER_CODE=0'
        $r.Out | Should -Match 'DRIVER_GH_TOKEN=CALLER_SENTINEL_GH'
        $r.Out | Should -Match 'DRIVER_GITHUB_TOKEN=CALLER_SENTINEL_GITHUB'
        $r.Out | Should -Match 'OUT token=alice args=pr\|view\|5606'
        $lines = @(Get-Content -LiteralPath $bin.Log)
        $lines[0] | Should -BeExactly 'CALL auth-token user=alice gh_token_env=unset'
        $lines[2] | Should -BeExactly 'CALL exec gh_token=set github_token_env=unset login=alice args=pr|view|5606'
        Assert-NoLeak -Text $r.Out -LogPath $bin.Log
    }

    It 'login comparison is case-insensitive' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsPs1 -Account 'ALICE' -GhArgs @('pr', 'view', '1') }
        $r.Code | Should -Be 0
        $r.Out | Should -Match 'OUT token=alice args=pr\|view\|1'
        $r.Out | Should -Match '\[gh-as\] gh pr as ALICE'
        $lines = @(Get-Content -LiteralPath $bin.Log)
        $lines[0] | Should -BeExactly 'CALL auth-token user=ALICE gh_token_env=unset'
    }

    It 'never issues gh auth switch/login/logout (the shim would journal FORBIDDEN and exit 99)' {
        $null = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsPs1 -Account 'alice' -GhArgs @('pr', 'view', '1') }
        $null = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsPs1 -Account 'eve' -GhArgs @('pr', 'view', '1') }
        $null = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsPs1 -Account 'dud' -GhArgs @('pr', 'view', '1') }
        $log = Get-CallLog $bin.Log
        $log | Should -Not -Match 'FORBIDDEN'
        $log | Should -Not -Match 'auth (switch|login|logout)'
    }
}

Describe 'gh-as.sh - Bash wrapper' -Skip:(-not $haveBash) {
    BeforeEach { $bin = New-FakeBin -Kind 'sh' }

    It 'happy path: stored token read with GH_TOKEN absent, identity asserted, command run under alice token, trace on stderr only' {
        $err = Join-Path $bin.Dir 'stderr.txt'
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsShSplit -Account 'alice' -GhArgs @('pr', 'view', '5606') -ErrFile $err }
        $r.Code | Should -Be 0
        $r.Stdout | Should -Match 'OUT token=alice args=pr\|view\|5606'
        $r.Stdout | Should -Not -Match '\[gh-as\]'
        $r.Stderr | Should -Match '\[gh-as\] gh pr as alice \(identity asserted by GET /user'
        $lines = @(Get-Content -LiteralPath $bin.Log)
        $lines.Count | Should -Be 3
        $lines[0] | Should -BeExactly 'CALL auth-token user=alice gh_token_env=unset'
        $lines[1] | Should -BeExactly 'CALL api-user gh_token_env=set'
        $lines[2] | Should -BeExactly 'CALL exec gh_token=set github_token_env=unset login=alice args=pr|view|5606'
        Assert-NoLeak -Text ($r.Stdout + "`n" + $r.Stderr) -LogPath $bin.Log
    }

    It 'arguments with spaces reach gh as one argument' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsSh -Account 'alice' -GhArgs @('pr', 'comment', '1', '--body', 'hello world') }
        $r.Code | Should -Be 0
        $r.Out | Should -Match 'OUT token=alice args=pr\|comment\|1\|--body\|hello world'
        (Get-CallLog $bin.Log) | Should -Match 'CALL exec gh_token=set github_token_env=unset login=alice args=pr\|comment\|1\|--body\|hello world'
    }

    It 'propagates gh exit code (7) after the trace and the identity assertion' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsSh -Account 'alice' -GhArgs @('fail', '7') }
        $r.Code | Should -Be 7
        $r.Out | Should -Match 'OUT token=alice args=fail\|7'
        $r.Out | Should -Match '\[gh-as\] gh fail as alice'
        (Get-CallLog $bin.Log) | Should -Match 'CALL exec gh_token=set github_token_env=unset login=alice args=fail\|7'
    }

    It 'refuses the auth subcommand with 64 before any gh call, never serving a token' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsSh -Account 'alice' -GhArgs @('auth', 'switch', '--user', 'bob') }
        $r.Code | Should -Be 64
        $r.Out | Should -Match 'does not go through gh-as'
        Test-Path -LiteralPath $bin.Log | Should -BeFalse
        $r2 = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsSh -Account 'alice' -GhArgs @('auth', 'token', '--user', 'bob') }
        $r2.Code | Should -Be 64
        Test-Path -LiteralPath $bin.Log | Should -BeFalse
        $r2.Out | Should -Not -Match 'tok_'
    }

    It 'refuses auth behind leading global options with 64 before any gh call' {
        foreach ($g in @(
            @('--hostname', 'github.com', 'auth', 'status'),
            @('--hostname=github.com', 'auth', 'token', '--user', 'bob'),
            @('-R', 'x', 'auth', 'status'),
            @('--repo', 'x', 'auth', 'login')
        )) {
            $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsSh -Account 'alice' -GhArgs $g }
            $r.Code | Should -Be 64
            $r.Out | Should -Match 'does not go through gh-as'
        }
        Test-Path -LiteralPath $bin.Log | Should -BeFalse
    }

    It 'passes leading global options through to gh for a non-auth command' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsSh -Account 'alice' -GhArgs @('--hostname', 'github.com', 'pr', 'view', '1') }
        $r.Code | Should -Be 0
        $r.Out | Should -Match 'OUT token=alice args=--hostname\|github.com\|pr\|view\|1'
        $r.Out | Should -Match '\[gh-as\] gh pr as alice'
    }

    It 'rejects an account name outside the GitHub login alphabet with 64 before any gh call' {
        foreach ($bad in @('alice bob', '$(id)', 'alice;id')) {
            $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsSh -Account $bad -GhArgs @('pr', 'view', '1') }
            $r.Code | Should -Be 64
            $r.Out | Should -Match 'not a GitHub login'
        }
        Test-Path -LiteralPath $bin.Log | Should -BeFalse
    }

    It 'accepts the [bot] suffix in an account name' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsSh -Account 'coursia-lane[bot]' -GhArgs @('pr', 'view', '1') }
        $r.Code | Should -Be 0
        $r.Out | Should -Match 'OUT token=coursia-lane\[bot\] args=pr\|view\|1'
        (Get-CallLog $bin.Log) | Should -Match 'CALL exec gh_token=set github_token_env=unset login=coursia-lane\[bot\] args=pr\|view\|1'
    }

    It 'no stored credential: exit 2, nothing run beyond the token read' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsSh -Account 'ghost' -GhArgs @('pr', 'view', '1') }
        $r.Code | Should -Be 2
        $r.Out | Should -Match "no stored credential for account 'ghost'"
        $lines = @(Get-Content -LiteralPath $bin.Log)
        $lines.Count | Should -Be 1
        $lines[0] | Should -BeExactly 'CALL auth-token user=ghost gh_token_env=unset'
        (Get-CallLog $bin.Log) | Should -Not -Match 'CALL exec'
    }

    It 'token resolving to another login: exit 3, no command run' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsSh -Account 'eve' -GhArgs @('pr', 'view', '1') }
        $r.Code | Should -Be 3
        $r.Out | Should -Match "the stored token of 'eve' resolves to 'mallory'"
        $lines = @(Get-Content -LiteralPath $bin.Log)
        $lines.Count | Should -Be 2
        (Get-CallLog $bin.Log) | Should -Not -Match 'CALL exec'
        Assert-NoLeak -Text $r.Out -LogPath $bin.Log
    }

    It 'identity that cannot be asserted: exit 3, no command run' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsSh -Account 'dud' -GhArgs @('pr', 'view', '1') }
        $r.Code | Should -Be 3
        $r.Out | Should -Match "the identity of account 'dud' could not be asserted"
        (Get-CallLog $bin.Log) | Should -Not -Match 'CALL exec'
    }

    It 'gh not found on PATH: exit 127' {
        $empty = Join-Path $bin.Dir 'empty'
        New-Item -ItemType Directory -Path $empty -Force | Out-Null
        $r = Invoke-WithPath $empty { Invoke-GhAsSh -Account 'alice' -GhArgs @('pr', 'view', '1') }
        $r.Code | Should -Be 127
        $r.Out | Should -Match 'gh not found on PATH'
    }

    It 'missing account or missing command: usage, exit 64, no gh call' {
        $r = Invoke-GhAsSh
        $r.Code | Should -Be 64
        $r.Out | Should -Match 'usage: bash scripts/github/gh-as\.sh'
        $r2 = Invoke-GhAsSh -Account 'alice'
        $r2.Code | Should -Be 64
        $r2.Out | Should -Match 'usage: bash scripts/github/gh-as\.sh'
        Test-Path -LiteralPath $bin.Log | Should -BeFalse
    }

    It 'restores the caller environment and clears GH_TOKEN around the stored-token read' {
        $driverSh = @'
export GH_TOKEN=CALLER_SENTINEL_GH
export GITHUB_TOKEN=CALLER_SENTINEL_GITHUB
bash "$1" alice pr view 5606
echo "DRIVER_CODE=$?"
echo "DRIVER_GH_TOKEN=$GH_TOKEN"
echo "DRIVER_GITHUB_TOKEN=$GITHUB_TOKEN"
'@
        $driverPath = Join-Path $bin.Dir 'driver.sh'
        [IO.File]::WriteAllText($driverPath, (($driverSh -replace "`r`n", "`n").TrimEnd("`n")) + "`n", [Text.Encoding]::ASCII)
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-BashScript -ScriptPath $driverPath -MoreArgs @($script:GhAsSh -replace '\\', '/') }
        $r.Out | Should -Match 'DRIVER_CODE=0'
        $r.Out | Should -Match 'DRIVER_GH_TOKEN=CALLER_SENTINEL_GH'
        $r.Out | Should -Match 'DRIVER_GITHUB_TOKEN=CALLER_SENTINEL_GITHUB'
        $r.Out | Should -Match 'OUT token=alice args=pr\|view\|5606'
        $lines = @(Get-Content -LiteralPath $bin.Log)
        $lines[0] | Should -BeExactly 'CALL auth-token user=alice gh_token_env=unset'
        $lines[2] | Should -BeExactly 'CALL exec gh_token=set github_token_env=unset login=alice args=pr|view|5606'
        Assert-NoLeak -Text $r.Out -LogPath $bin.Log
    }

    It 'login comparison is case-insensitive' {
        $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsSh -Account 'ALICE' -GhArgs @('pr', 'view', '1') }
        $r.Code | Should -Be 0
        $r.Out | Should -Match 'OUT token=alice args=pr\|view\|1'
        $r.Out | Should -Match '\[gh-as\] gh pr as ALICE'
        $lines = @(Get-Content -LiteralPath $bin.Log)
        $lines[0] | Should -BeExactly 'CALL auth-token user=ALICE gh_token_env=unset'
    }

    It 'never issues gh auth switch/login/logout (the shim would journal FORBIDDEN and exit 99)' {
        $null = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsSh -Account 'alice' -GhArgs @('pr', 'view', '1') }
        $null = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsSh -Account 'eve' -GhArgs @('pr', 'view', '1') }
        $null = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-GhAsSh -Account 'dud' -GhArgs @('pr', 'view', '1') }
        $log = Get-CallLog $bin.Log
        $log | Should -Not -Match 'FORBIDDEN'
        $log | Should -Not -Match 'auth (switch|login|logout)'
    }
}

Describe 'published gh-as examples (#5533 review)' {
    # The wrapper already runs gh: published examples must not add a second `gh` word
    # (`gh-as.sh <compte> gh pr ...` fails with unknown command "gh" for "gh").
    It 'never shows gh-as invoked with a second gh word' {
        $files = @(
            '.claude/commands/coordinate.md'
            '.claude/rules/pr-mandatory.md'
            'docs/harness/HARNESS-OVERVIEW.md'
            'docs/harness/coordinator-specific/scheduled-coordinator.md'
            'docs/harness/reference/gh-identity-concurrency.md'
            'docs/harness/reference/pr-trivial-merge-policy.md'
            'docs/harness/reference/pr-workflow-guards.md'
            'docs/scheduler/connector-v3-spec.md'
        )
        $pattern = 'gh-as\.(?:sh|ps1)(?:\s+-Account)?\s+\S+\s+gh\s+(?:pr|api|issue|auth|repo|release|workflow|label|run|search)\b'
        foreach ($rel in $files) {
            $path = Join-Path $script:RepoRoot $rel
            $text = [IO.File]::ReadAllText($path)
            $hits = @([regex]::Matches($text, $pattern, [Text.RegularExpressions.RegexOptions]::IgnoreCase) | ForEach-Object { "$rel :: $($_.Value)" })
            $hits | Should -BeNullOrEmpty
        }
    }
}