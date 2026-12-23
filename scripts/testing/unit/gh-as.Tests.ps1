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
#      FORBIDDEN et sort 99) ;
#   7. garde des comptes masques (#5494) : avant une commande qui ECRIT, une requete
#      SANS jeton sur /users/<compte> -- 404 -> refus 65, rien n'est execute, le
#      message nomme un compte affiche ; 200 -> la commande passe sans avertissement ;
#      toute autre reponse, pas de reseau compris -> la commande passe, avec UNE ligne
#      d'avertissement ; une lecture n'est jamais refusee ni sonde ; GH_AS_ALLOW_HIDDEN=1
#      force. Le compte sonde est `hidden` (repond 404 quand Set-ProbeAnswer le liste).
#
# Le faux gh journalise `gh_token_env=set|unset` (jamais la valeur du jeton).
# Accounts : alice -> alice ; eve -> le jeton d'eve resout vers `mallory` (mismatch) ;
# dud -> jeton que /user refuse (identite non assertable) ; ghost -> aucun credential ;
# hidden -> compte sain, masque sur GitHub quand le faux curl le liste.
# Le faux curl (curl.ps1 sous Windows, script sh sous POSIX) journalise l'URL dans
# curl.log et repond selon hidden.txt et curl.mode (ok | 403 | down). Il ecrit sa
# reponse dans le pipeline (Write-Output), jamais [Console]::Write : un ecran direct
# echappe a la capture. Cote bash, Invoke-WithPath pointe BASH_ENV vers le shim
# (Git Bash place /mingw64/bin avant le PATH herite ; le chemin y est ecrit en forme
# MSYS `/c/...`, `C:/...` serait coupe au deux-points).
# stdout/stderr sont captures par Invoke-SplitCall : cmd.exe sous Windows, sinon la
# redirection de PowerShell 5.1 reecrit la premiere ligne stderr en error record
# (CategoryInfo cite le texte -> une ligne d'avertissement se compte deux).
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

    $script:Tokens = @('tok_alice_FAKE_0001', 'tok_bob_FAKE_0002', 'tok_eve_FAKE_0003', 'tok_dud_FAKE_0004', 'tok_bot_FAKE_0005', 'tok_hidden_FAKE_0006')
    $script:AccountsText = @(
        'alice|tok_alice_FAKE_0001|alice'
        'bob|tok_bob_FAKE_0002|bob'
        'eve|tok_eve_FAKE_0003|mallory'
        'dud|tok_dud_FAKE_0004|'
        'coursia-lane[bot]|tok_bot_FAKE_0005|coursia-lane[bot]'
        'hidden|tok_hidden_FAKE_0006|hidden'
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

            # Faux curl (#5494) : l'enveloppe resout `curl` en Application ou
            # ExternalScript (jamais l'alias Invoke-WebRequest de PowerShell 5.1), donc
            # un curl.ps1 du repertoire du shim passe avant tout curl.exe du PATH.
            $curlShim = @'
$ErrorActionPreference = 'Continue'
$dir = $PSScriptRoot
$argv = @($args | ForEach-Object { "$_" })
$url = $argv | Where-Object { $_ -match '^https://api\.github\.com/users/' } | Select-Object -Last 1
[IO.File]::AppendAllText((Join-Path $dir 'curl.log'), ('CALL users-probe ' + "$url" + "`n"))
$modeFile = Join-Path $dir 'curl.mode'
$mode = if (Test-Path -LiteralPath $modeFile) { "$(Get-Content -LiteralPath $modeFile -Raw)".Trim() } else { 'ok' }
if ($mode -eq 'down') { exit 6 }
if ($mode -eq '403') { Write-Output '403'; exit 0 }
$login = "$url".Substring('https://api.github.com/users/'.Length).Replace('%5B', '[').Replace('%5D', ']')
$hidden = @()
$hiddenFile = Join-Path $dir 'hidden.txt'
if (Test-Path -LiteralPath $hiddenFile) { $hidden = @(Get-Content -LiteralPath $hiddenFile | Where-Object { $_ }) }
$answer = '200'
foreach ($h in $hidden) { if ($h -ieq $login) { $answer = '404' } }
# Write-Output, never [Console]::Write: the wrapper captures what the pipeline
# yields; a console write goes straight to the handle and the capture is empty.
Write-Output $answer
exit 0
'@
            [IO.File]::WriteAllText((Join-Path $dir 'curl.ps1'), $curlShim, [Text.UTF8Encoding]::new($false))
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

            # Faux curl (#5494) : journalise l'URL demandee (jamais un jeton) et repond
            # selon hidden.txt (logins qui repondent 404) et curl.mode (ok | 403 | down).
            # Jamais `grep -iF` : le grep 3.0 de Git pour Windows s'arrete (134) sur -i avec -F
            # (mesure sur ai-01, git 2.50.1) ; la casse est pliee par tr.
            $curlTemplate = @'
#!/bin/sh
DIR='__DIR__'
url=''
for a in "$@"; do
    case "$a" in https://api.github.com/users/*) url="$a" ;; esac
done
printf 'CALL users-probe %s\n' "$url" >> "$DIR/curl.log"
mode=ok
if [ -f "$DIR/curl.mode" ]; then mode=$(cat "$DIR/curl.mode"); fi
if [ "$mode" = 'down' ]; then exit 6; fi
if [ "$mode" = '403' ]; then printf '403'; exit 0; fi
login="${url##*/}"
login=$(printf '%s' "$login" | sed 's/%5B/[/g; s/%5D/]/g' | tr 'A-Z' 'a-z')
if [ -f "$DIR/hidden.txt" ] && tr 'A-Z' 'a-z' < "$DIR/hidden.txt" | grep -Fx -- "$login" >/dev/null 2>&1; then
    printf '404'
else
    printf '200'
fi
exit 0
'@
            $curlPath = Join-Path $dir 'curl'
            $curlBody = ($curlTemplate.Replace('__DIR__', $posixDir) -replace "`r`n", "`n").TrimEnd("`n") + "`n"
            [IO.File]::WriteAllText($curlPath, $curlBody, [Text.Encoding]::ASCII)
            if ($script:HostIsWindows) { & $script:BashExe -c "chmod +x '$posixDir/curl'" }
            else { & chmod +x $curlPath }
            # Git Bash puts /mingw64/bin and /usr/bin BEFORE every inherited PATH
            # (measured on the seat), so PATH alone cannot put the fake curl first.
            # bash sources $BASH_ENV before a non-interactive script: Invoke-WithPath
            # points it here for the duration of the call. The directory goes in in
            # the form bash reads a PATH: `C:/x` would be cut at the colon.
            $msysDir = $posixDir
            if ($posixDir -match '^(?<drive>[A-Za-z]):/(?<rest>.*)$') {
                $msysDir = '/' + $Matches['drive'].ToLowerInvariant() + '/' + $Matches['rest']
            }
            [IO.File]::WriteAllText((Join-Path $dir 'bash-env.sh'), "PATH='$msysDir':`"`$PATH`"`n", [Text.Encoding]::ASCII)
        }
        return [pscustomobject]@{ Dir = $dir; Log = (Join-Path $dir 'calls.log') }
    }

    function Get-ShimPath([string]$Dir) {
        return "$Dir$([IO.Path]::PathSeparator)$env:PATH"
    }

    function Invoke-WithPath {
        param([string]$PathValue, [scriptblock]$Body)
        $saved = $env:PATH
        $savedBashEnv = $env:BASH_ENV
        $shimDir = ($PathValue -split [IO.Path]::PathSeparator)[0]
        $bashEnvFile = Join-Path $shimDir 'bash-env.sh'
        try {
            $env:PATH = $PathValue
            # A sh-only shim carries bash-env.sh (see New-FakeBin): bash sources it
            # before running the wrapper, putting the fake curl ahead of /mingw64/bin.
            if (Test-Path -LiteralPath $bashEnvFile) { $env:BASH_ENV = $bashEnvFile }
            & $Body
        }
        finally {
            $env:PATH = $saved
            if ($null -eq $savedBashEnv) { Remove-Item -LiteralPath Env:BASH_ENV -ErrorAction SilentlyContinue }
            else { $env:BASH_ENV = $savedBashEnv }
        }
    }

    function Get-CallLog([string]$LogPath) {
        if (-not (Test-Path -LiteralPath $LogPath)) { return '' }
        return (Get-Content -LiteralPath $LogPath -Raw)
    }

    # --- garde des comptes masques (#5494) -----------------------------------
    # Reponse du faux curl : Hidden = logins qui repondent 404 ; Mode = ok | 403 | down.
    function Set-ProbeAnswer {
        param([string]$Dir, [string[]]$Hidden = @(), [ValidateSet('ok', '403', 'down')][string]$Mode = 'ok')
        $lines = if ($Hidden.Count -gt 0) { ($Hidden -join "`n") + "`n" } else { '' }
        [IO.File]::WriteAllText((Join-Path $Dir 'hidden.txt'), $lines, [Text.Encoding]::ASCII)
        [IO.File]::WriteAllText((Join-Path $Dir 'curl.mode'), "$Mode`n", [Text.Encoding]::ASCII)
    }

    # URLs demandees au faux curl, dans l'ordre (vide = aucune requete).
    function Get-ProbeUrls([string]$Dir) {
        $path = Join-Path $Dir 'curl.log'
        if (-not (Test-Path -LiteralPath $path)) { return @() }
        return @(Get-Content -LiteralPath $path | Where-Object { $_ } | ForEach-Object { $_ -replace '^CALL users-probe ', '' })
    }

    function Invoke-Wrapper {
        param([string]$Kind, [string]$Account, [string[]]$GhArgs, [string]$ErrFile)
        if ($Kind -eq 'ps1') {
            if ($ErrFile) { return Invoke-GhAsPs1Split -Account $Account -GhArgs $GhArgs -ErrFile $ErrFile }
            return Invoke-GhAsPs1 -Account $Account -GhArgs $GhArgs
        }
        if ($ErrFile) { return Invoke-GhAsShSplit -Account $Account -GhArgs $GhArgs -ErrFile $ErrFile }
        return Invoke-GhAsSh -Account $Account -GhArgs $GhArgs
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

    # Runs an executable with stdout and stderr captured in two files, as the text
    # the program writes. On Windows PowerShell 5.1 a native command's `2> file` is
    # NOT raw (measured on the seat): the first stderr line comes as a decorated
    # error record (`bash.exe : <text>`, `+ CategoryInfo` quoting the text,
    # `+ FullyQualifiedErrorId`), so one warning line read as two. cmd.exe's
    # redirection does not reword. No argument may carry a double quote, a percent
    # sign or a newline: the line is quoted for cmd.exe, not escaped.
    function Invoke-SplitCall {
        param(
            [Parameter(Mandatory)][string]$Exe,
            [string[]]$Arguments = @(),
            [Parameter(Mandatory)][string]$OutFile,
            [Parameter(Mandatory)][string]$ErrFile
        )
        $ErrorActionPreference = 'Continue'
        foreach ($item in @($Exe) + @($Arguments) + @($OutFile, $ErrFile)) {
            if ("$item" -match '["%\r\n]') {
                throw "Invoke-SplitCall: a double quote, a percent sign or a newline cannot be passed through cmd.exe ('$item')."
            }
        }
        if ($script:HostIsWindows) {
            $line = (@(@($Exe) + @($Arguments) | ForEach-Object { '"' + "$_" + '"' }) -join ' ') + " 2>`"$ErrFile`" 1>`"$OutFile`""
            & "$env:SystemRoot\System32\cmd.exe" /d /s /c $line | Out-Null
            $code = $LASTEXITCODE
        }
        else {
            $null = @(& $Exe @Arguments 2> $ErrFile > $OutFile)
            $code = $LASTEXITCODE
        }
        $stdout = if (Test-Path -LiteralPath $OutFile) { @(Get-Content -LiteralPath $OutFile | ForEach-Object { "$_" }) } else { @() }
        $stderr = if (Test-Path -LiteralPath $ErrFile) { Get-Content -LiteralPath $ErrFile -Raw } else { '' }
        return [pscustomobject]@{ Code = $code; Stdout = ($stdout -join "`n"); Stderr = "$stderr" }
    }

    function Invoke-GhAsPs1Split {
        param([string]$Account, [string[]]$GhArgs = @(), [string]$ErrFile)
        $all = @('-NoProfile', '-File', $script:GhAsPs1, '-Account', $Account) + $GhArgs
        return Invoke-SplitCall -Exe $script:HostExe -Arguments $all -OutFile "$ErrFile.stdout" -ErrFile $ErrFile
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
        $all = @(($script:GhAsSh -replace '\\', '/'), $Account) + $GhArgs
        return Invoke-SplitCall -Exe $script:BashExe -Arguments $all -OutFile "$ErrFile.stdout" -ErrFile $ErrFile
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

Describe 'hidden-account guard (#5494, decision 8003220179)' {
    # What a HIDDEN account posts is invisible to the other lanes. Before a command
    # that WRITES, each wrapper asks GitHub without a token (GET /users/<account>):
    # 404 -> refused, 65, nothing run; 200 -> the command runs; any other answer, no
    # network included -> the command runs, with ONE warning line. A read is never
    # refused and never asked about.
    foreach ($kind in @('ps1', 'sh')) {
        # -Foreach hands the value fixed at discovery to BeforeEach/It/AfterEach at run
        # time (measured, Pester 6.1): the loop variable itself is empty inside an It.
        Context "$kind wrapper" -Foreach @{ Kind = $kind } -Skip:($kind -eq 'sh' -and -not $haveBash) {
            BeforeEach {
                $bin = New-FakeBin -Kind $Kind
                Remove-Item -LiteralPath Env:GH_AS_ALLOW_HIDDEN -ErrorAction SilentlyContinue
                Remove-Item -LiteralPath Env:GH_AS_SHOWN_ACCOUNT -ErrorAction SilentlyContinue
            }
            AfterEach {
                Remove-Item -LiteralPath Env:GH_AS_ALLOW_HIDDEN -ErrorAction SilentlyContinue
                Remove-Item -LiteralPath Env:GH_AS_SHOWN_ACCOUNT -ErrorAction SilentlyContinue
            }

            It 'refuses a write under a hidden account with 65 before gh runs, and names an account that is shown' {
                Set-ProbeAnswer -Dir $bin.Dir -Hidden @('hidden')
                $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-Wrapper -Kind $Kind -Account 'hidden' -GhArgs @('pr', 'comment', '1', '--body', 'x') }
                $r.Code | Should -Be 65
                $r.Out | Should -Match '\[gh-as\] REFUSED \(65\): account ''hidden'' is hidden on GitHub'
                $r.Out | Should -Match 'GET /users/hidden without a token answered 404'
                $r.Out | Should -Match "Use an account that is shown instead, e\.g\. 'jsboige' \(GET /users/jsboige without a token answered 200\)\. GH_AS_ALLOW_HIDDEN=1 forces"
                # The identity was asserted first (the request is paid only when the
                # command would really run), then nothing was run.
                $lines = @(Get-Content -LiteralPath $bin.Log)
                $lines.Count | Should -Be 2
                $lines[1] | Should -BeExactly 'CALL api-user gh_token_env=set'
                (Get-CallLog $bin.Log) | Should -Not -Match 'CALL exec'
                Get-ProbeUrls $bin.Dir | Should -Be @('https://api.github.com/users/hidden', 'https://api.github.com/users/jsboige')
                Assert-NoLeak -Text $r.Out -LogPath $bin.Log
            }

            It 'GH_AS_ALLOW_HIDDEN=1 forces the write: gh runs and no request is made' {
                Set-ProbeAnswer -Dir $bin.Dir -Hidden @('hidden')
                $r = Invoke-WithPath (Get-ShimPath $bin.Dir) {
                    $env:GH_AS_ALLOW_HIDDEN = '1'
                    Invoke-Wrapper -Kind $Kind -Account 'hidden' -GhArgs @('pr', 'comment', '1', '--body', 'x')
                }
                $r.Code | Should -Be 0
                (Get-CallLog $bin.Log) | Should -Match 'CALL exec gh_token=set github_token_env=unset login=hidden args=pr\|comment\|1\|--body\|x'
                Get-ProbeUrls $bin.Dir | Should -BeNullOrEmpty
            }

            It 'a shown account writes with no warning and exactly one request' {
                $err = Join-Path $bin.Dir 'stderr.txt'
                Set-ProbeAnswer -Dir $bin.Dir
                $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-Wrapper -Kind $Kind -Account 'alice' -GhArgs @('pr', 'comment', '1', '--body', 'x') -ErrFile $err }
                $r.Code | Should -Be 0
                (Get-CallLog $bin.Log) | Should -Match 'CALL exec gh_token=set github_token_env=unset login=alice args=pr\|comment\|1\|--body\|x'
                $r.Stderr | Should -Not -Match 'WARNING'
                $r.Stdout | Should -Not -Match '\[gh-as\]'
                Get-ProbeUrls $bin.Dir | Should -Be @('https://api.github.com/users/alice')
            }

            It 'any other answer (403) lets the write run, with ONE warning line' {
                $err = Join-Path $bin.Dir 'stderr.txt'
                Set-ProbeAnswer -Dir $bin.Dir -Mode '403'
                $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-Wrapper -Kind $Kind -Account 'alice' -GhArgs @('pr', 'comment', '1', '--body', 'x') -ErrFile $err }
                $r.Code | Should -Be 0
                (Get-CallLog $bin.Log) | Should -Match 'CALL exec gh_token=set github_token_env=unset login=alice'
                $warnings = @(($r.Stderr -split "`n") | Where-Object { $_ -match '^\[gh-as\] WARNING:' })
                $warnings.Count | Should -Be 1
                $r.Stderr | Should -Match "\[gh-as\] WARNING: could not tell whether account 'alice' is shown on GitHub \(GET /users/alice without a token answered '403'\); the command runs"
                Assert-NoLeak -Text ($r.Stdout + "`n" + $r.Stderr) -LogPath $bin.Log
            }

            It 'no network lets the write run, with ONE warning line' {
                $err = Join-Path $bin.Dir 'stderr.txt'
                Set-ProbeAnswer -Dir $bin.Dir -Mode 'down'
                $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-Wrapper -Kind $Kind -Account 'alice' -GhArgs @('pr', 'comment', '1', '--body', 'x') -ErrFile $err }
                $r.Code | Should -Be 0
                (Get-CallLog $bin.Log) | Should -Match 'CALL exec gh_token=set github_token_env=unset login=alice'
                $warnings = @(($r.Stderr -split "`n") | Where-Object { $_ -match '^\[gh-as\] WARNING:' })
                $warnings.Count | Should -Be 1
                $r.Stderr | Should -Match "GET /users/alice without a token answered '000'\); the command runs"
            }

            It 'a read is never refused and never asked about, even under a hidden account' {
                Set-ProbeAnswer -Dir $bin.Dir -Hidden @('hidden')
                foreach ($g in @(@('pr', 'view', '1'), @('issue', 'list'), @('api', 'user'), @('api', 'repos/o/r/issues'), @('search', 'prs', 'x'))) {
                    $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-Wrapper -Kind $Kind -Account 'hidden' -GhArgs $g }
                    $r.Code | Should -Be 0
                    $r.Out | Should -Not -Match 'REFUSED'
                    $r.Out | Should -Not -Match 'WARNING'
                }
                Get-ProbeUrls $bin.Dir | Should -BeNullOrEmpty
                (Get-CallLog $bin.Log) | Should -Match 'CALL exec gh_token=set github_token_env=unset login=hidden args=pr\|view\|1'
            }

            It 'every issue/pr subcommand that writes is refused under a hidden account, before gh runs' {
                Set-ProbeAnswer -Dir $bin.Dir -Hidden @('hidden')
                foreach ($g in @(
                    @('issue', 'create', '--title', 't'), @('issue', 'comment', '1', '--body', 'x'), @('issue', 'close', '1'),
                    @('issue', 'reopen', '1'), @('issue', 'edit', '1', '--add-label', 'l'),
                    @('pr', 'create', '--title', 't'), @('pr', 'comment', '1', '--body', 'x'), @('pr', 'close', '1'),
                    @('pr', 'reopen', '1'), @('pr', 'edit', '1', '--title', 't'), @('pr', 'review', '1', '--approve'), @('pr', 'merge', '1')
                )) {
                    $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-Wrapper -Kind $Kind -Account 'hidden' -GhArgs $g }
                    $r.Code | Should -Be 65
                    $r.Out | Should -Match '\[gh-as\] REFUSED \(65\)'
                }
                (Get-CallLog $bin.Log) | Should -Not -Match 'CALL exec'
            }

            It 'gh api is refused with a payload or a non-GET method, never with -X GET' {
                Set-ProbeAnswer -Dir $bin.Dir -Hidden @('hidden')
                foreach ($g in @(
                    @('api', 'repos/o/r/issues/1/comments', '-f', 'body=x'),
                    @('api', 'repos/o/r/issues/1/comments', '--raw-field', 'body=x'),
                    @('api', 'repos/o/r/issues', '--input', 'body.json'),
                    @('api', 'graphql', '-f', 'query=x'),
                    @('api', '-X', 'POST', 'repos/o/r/issues'),
                    @('api', '-X', 'DELETE', 'repos/o/r/issues/1/labels'),
                    @('api', '--method', 'PATCH', 'repos/o/r/issues/1'),
                    @('api', '--method=PUT', 'repos/o/r/issues/1'),
                    @('api', '-XPOST', 'repos/o/r/issues'),
                    @('api', '-X=POST', 'repos/o/r/issues'),
                    @('api', '-XDELETE', 'repos/o/r/issues/1/labels'),
                    @('api', '--method=PATCH', 'repos/o/r/issues/1'),
                    @('api', 'repos/o/r/issues/1/comments', '-fbody=x'),
                    @('api', 'repos/o/r/issues/1/comments', '-Fbody=x'),
                    @('api', 'repos/o/r/issues/1/comments', '-f=body=x'),
                    @('api', 'repos/o/r/issues/1/comments', '-F=body=x'),
                    @('api', 'repos/o/r/issues/1/comments', '--raw-field=body=x'),
                    @('api', 'repos/o/r/issues/1/comments', '--field=body=x'),
                    @('api', 'repos/o/r/issues/1/comments', '--field=body=@x'),
                    @('api', 'repos/o/r/issues/1/comments', '--raw-field', 'GET'),
                    @('api', 'repos/o/r/issues', '--input=body.json'),
                    @('api', 'repos/o/r/issues/1/comments', '-f'),
                    @('api', 'repos/o/r/issues/1/comments', '-F')
                )) {
                    $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-Wrapper -Kind $Kind -Account 'hidden' -GhArgs $g }
                    $r.Code | Should -Be 65 -Because "these args write: $($g -join ' ')"
                }
                (Get-CallLog $bin.Log) | Should -Not -Match 'CALL exec'
                foreach ($g in @(
                    @('api', '-X', 'GET', 'search/issues', '-f', 'q=repo:o/r'),
                    @('api', '--method=GET', 'repos/o/r/issues', '-F', 'state=open'),
                    @('api', '-Xget', 'repos/o/r/issues'),
                    @('api', '-X=get', 'repos/o/r/issues'),
                    @('api', 'repos/o/r/issues')
                )) {
                    $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-Wrapper -Kind $Kind -Account 'hidden' -GhArgs $g }
                    $r.Code | Should -Be 0
                }
                (Get-CallLog $bin.Log) | Should -Match 'CALL exec .*args=api\|-X\|GET\|search/issues\|-f\|q=repo:o/r'
            }

            It 'never refuses --help, on a writing subcommand or on api (it sends nothing)' {
                Set-ProbeAnswer -Dir $bin.Dir -Hidden @('hidden')
                foreach ($g in @(
                    @('issue', 'create', '--help'), @('pr', 'merge', '--help'), @('pr', 'review', '-h'),
                    @('issue', 'close', '1', '--help'),
                    @('api', '--help'), @('api', '-h'),
                    @('api', 'user', '--help'), @('api', '-X', 'POST', 'user', '--help'),
                    @('api', '-fbody=x', '--help', 'user')
                )) {
                    $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-Wrapper -Kind $Kind -Account 'hidden' -GhArgs $g }
                    $r.Code | Should -Be 0 -Because "--help prints the local usage: $($g -join ' ')"
                    $r.Out | Should -Not -Match 'REFUSED'
                }
                # Not one probe: a help request is not asked about at all.
                Get-ProbeUrls $bin.Dir | Should -BeNullOrEmpty
                (Get-CallLog $bin.Log) | Should -Match 'CALL exec .*args=api\|-X\|POST\|user\|--help'
            }

            It 'names the account GH_AS_SHOWN_ACCOUNT gives when it is shown, never one that is not' {
                Set-ProbeAnswer -Dir $bin.Dir -Hidden @('hidden', 'jsboige')
                $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-Wrapper -Kind $Kind -Account 'hidden' -GhArgs @('issue', 'comment', '1', '--body', 'x') }
                $r.Code | Should -Be 65
                $r.Out | Should -Match 'Use an account that is shown instead \(none measured: GET /users/jsboige without a token did not answer 200\)\. GH_AS_ALLOW_HIDDEN=1 forces'
                $r2 = Invoke-WithPath (Get-ShimPath $bin.Dir) {
                    $env:GH_AS_SHOWN_ACCOUNT = 'bob'
                    Invoke-Wrapper -Kind $Kind -Account 'hidden' -GhArgs @('issue', 'comment', '1', '--body', 'x')
                }
                $r2.Code | Should -Be 65
                $r2.Out | Should -Match "e\.g\. 'bob' \(GET /users/bob without a token answered 200\)"
                $r2.Out | Should -Not -Match "'jsboige'"
                Get-ProbeUrls $bin.Dir | Should -Be @('https://api.github.com/users/hidden', 'https://api.github.com/users/jsboige', 'https://api.github.com/users/hidden', 'https://api.github.com/users/bob')
            }

            It 'asks about a [bot] login percent-encoded' {
                Set-ProbeAnswer -Dir $bin.Dir -Hidden @('coursia-lane[bot]')
                $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-Wrapper -Kind $Kind -Account 'coursia-lane[bot]' -GhArgs @('pr', 'comment', '1', '--body', 'x') }
                $r.Code | Should -Be 65
                Get-ProbeUrls $bin.Dir | Should -Be @('https://api.github.com/users/coursia-lane%5Bbot%5D')
            }

            It 'the login comparison is case-insensitive on both sides' {
                Set-ProbeAnswer -Dir $bin.Dir -Hidden @('hidden')
                $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-Wrapper -Kind $Kind -Account 'HIDDEN' -GhArgs @('pr', 'comment', '1', '--body', 'x') }
                $r.Code | Should -Be 65
                $r.Out | Should -Match "account 'HIDDEN' is hidden on GitHub"
                (Get-CallLog $bin.Log) | Should -Not -Match 'CALL exec'
            }

            It 'asks only after the identity is asserted: a refused identity (2, 3) never reaches the request' {
                Set-ProbeAnswer -Dir $bin.Dir -Hidden @('eve', 'ghost', 'dud')
                foreach ($case in @(@('eve', 3), @('dud', 3), @('ghost', 2))) {
                    $r = Invoke-WithPath (Get-ShimPath $bin.Dir) { Invoke-Wrapper -Kind $Kind -Account $case[0] -GhArgs @('pr', 'comment', '1', '--body', 'x') }
                    $r.Code | Should -Be $case[1]
                }
                Get-ProbeUrls $bin.Dir | Should -BeNullOrEmpty
            }
        }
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