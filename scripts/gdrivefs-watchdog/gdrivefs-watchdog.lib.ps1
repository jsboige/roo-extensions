<#
.SYNOPSIS
    Decisions injectables du watchdog GDriveFS (defaut #4508 : kill confirme +
    repaired verifie par ecriture).

.DESCRIPTION
    Extraites de gdrivefs-watchdog.ps1 pour etre testables sous Pester sans
    monter reellement G: ni tuer de processus -- les sondes sont injectables.

    Defaut #4508 (mesure ai-01, nuit du 03/11, journal
    outputs/gdrivefs-watchdog/watchdog-20261103.log) :

    1. KILL SUR UN SEUL PROBE. 03:04:30 : UN timeout stat de 5 s sur un
       DriveFS VIVANT (pids 22556,23148) a suffit pour que le watchdog le tue
       (03:04:33). La maintenance automatique Windows (Defender, Chkdsk
       ProactiveScan, StorageSense, NGEN -- 02:55:37-02:58:52) rend un montage
       OCCUPE, pas coince : le kill a transforme une minute lente en coupure
       de 20 minutes. Un probe qui se recupere = occupe : on journalise, on ne
       tue pas.

    2. REPAIRED AVANT QUE LE DISQUE SOIT UTILISABLE. $script:repairs etait
       alimente des le retour de Start-Process (03:04:36), et le resume
       evenement 1000 "repaired" partait a 03:04:38 pendant que la ligne
       suivante du journal disait que G: n'existait pas encore. La meme nuit,
       C1 est passe vert a 03:18:28 alors qu'une ecriture profonde etait
       encore refusee a 03:23:05 (mesure NanoClaw 05:31Z) : stat+enum ne
       prouve pas l'aptitude a ecrire. "repaired" n'est emis qu'apres une
       ecriture sentinelle REUSSIE (ecriture + relecture + suppression dans un
       dossier profond du montage) ; sinon evenement distinct write-pending.

    Kill-switchs (parametres du script principal, style existant) :
      -ConfirmKillProbeSeconds 0  -> kill sur le premier probe echoue (legacy)
      -SkipWriteVerify            -> repaired des Start-Process (legacy)
      -WriteProbeTimeoutSeconds 0 -> sonde d'ecriture inline, sans borne (legacy)

    Follow-up ai-01 (03/11, meme #4508) :
      - Invoke-MountWriteProbe tourne dans un runner BORNE (pattern job) ;
        une ecriture bloquee meurt a TimeoutSeconds, pas au 5-min
        ExecutionTimeLimit de la tache, et la sentinelle ne fuit jamais
        (try/finally).
      - Test-WritePendingEscalation : apres N polls write-pending consecutifs,
        le verdict "disque inutilisable" atteint le canal survivant GitHub.

    Defaut #4843 (mesure ai-01, 20/11 07:24-12:15Z) -- le watchdog ne doit
    jamais aggraver une panne :
      - Resolve-DriveLaunchMethod : un appelant ELEVE delegue la relance au
        shell non eleve de l'utilisateur (explorer.exe), jamais un
        Start-Process direct du binaire qui heriterait du jeton admin.
      - Test-NoSurvivingInstance : un kill rate ne se suit JAMAIS d'une
        relance -- DriveFS est mono-instance, une relance a cote d'un
        survivant ne sert rien.
      - New-WatchdogInstanceMutex : trois watchdogs ont tourne dans la meme
        seconde (PT5M tue wscript, laisse pwsh vivant, IgnoreNew ne protege
        plus) -- un mutex nomme fait sortir le second exemplaire vivant.
      - Test-IsInLogonGrace + Get-InteractiveLogonTime : un Drive absent dans
        les premieres minutes apres le logon est le demarrage automatique de
        Drive en cours, pas une panne (relance elevee mesuree 50 s apres boot).

    PS 5.1 compatible : pas de ternaire, pas de ?., ASCII uniquement.
#>

function Confirm-C1Failure {
    # Regle 1 : un echec C1 sur une instance VIVANTE ne declenche un kill
    # qu'apres confirmation -- un second probe PLUS LONG dans le meme poll.
    # Un probe qui reussit = montage occupe (maintenance, scan), pas coince :
    # Confirmed=$false et l'appelant ne tue rien.
    # ConfirmSeconds <= 0 = kill-switch legacy : kill sur le seul premier probe,
    # sans executer le second (le court-circuit precede l'appel).
    # $RunProbe recoit le timeout en secondes et doit rendre une hashtable
    # { Live = bool; Reason = string } (la forme de Test-GDriveFSMountLive).
    # Tout resultat non exploitable ($null, pas de Live) est traite comme
    # CONFIRME : fail-closed, un probe muet ne sauve jamais une instance
    # potentiellement coincee... et ne la tue pas seul pour autant -- le
    # premier echec reste un echec, la question est la confirmation.
    #
    # #5634 : un timeout mesure AUSSI l'hote. Le 23/12 (ai-01, CPU a 100 %), les
    # deux sondes ont expire pendant que G: servait des lectures, et un Drive
    # vivant a ete tue. $RunWitness (optionnel, meme forme que $RunProbe) pose la
    # meme question a un disque local : s'il expire aussi, c'est l'hote qui est
    # lent, pas le montage -> Confirmed=$false, Reason 'host-starved'. Il n'est
    # consulte que sur un timeout : une erreur rendue est une reponse du montage.
    param(
        [string]$InitialReason,
        [int]$ConfirmSeconds,
        [scriptblock]$RunProbe,
        [scriptblock]$RunWitness
    )
    if ($ConfirmSeconds -le 0) {
        return @{ Confirmed = $true; Reason = 'legacy-single-probe' }
    }
    $second = & $RunProbe $ConfirmSeconds
    if ($second -and $second.Live) {
        return @{ Confirmed = $false; Reason = 'busy-recovered' }
    }
    $secondReason = 'probe-invalid'
    if ($second) { $secondReason = [string]$second.Reason }
    if ($RunWitness -and $secondReason -match 'timeout') {
        $witness = & $RunWitness $ConfirmSeconds
        if ($witness -and -not $witness.Live -and $witness.Reason -match 'timeout') {
            return @{ Confirmed = $false; Reason = "host-starved ($secondReason; witness: $($witness.Reason))" }
        }
    }
    return @{ Confirmed = $true; Reason = "confirmed-by-second-probe-${ConfirmSeconds}s ($secondReason)" }
}

function Invoke-MountWriteProbe {
    # Regle 2 : sonde d'ecriture PROFONDE. Ecrit une sentinelle sous
    # $FolderPath (cree au besoin), la relit, la supprime. C'est le veritable
    # critere "disque utilisable" : apres une relance, G: stat/enum reussit
    # pendant que les ecritures profondes sont encore refusees 15-20 min
    # (mesure 03/11 : C1 vert 03:18:28, ecriture refusee 03:23:05).
    # Rend @{ WriteOk = bool; Detail = string } ; ne leve jamais.
    # $Probe (optionnel) remplace l'implementation complete pour les tests
    # (runners CI ubuntu : aucun montage reel n'existe la-bas).
    #
    # Follow-up #4508 (ai-01, 03/11) : le worker tourne dans un runner BORNE
    # -- par defaut le pattern job de Invoke-BoundedMountProbe (Start-Job ->
    # Wait-Job -Timeout -> finally Stop-Job/Remove-Job). Une ecriture bloquee
    # mourait avant au ExecutionTimeLimit de 5 min de la tache, et IgnoreNew
    # sautait les polls suivants ; elle meurt maintenant a TimeoutSeconds.
    # TimeoutSeconds <= 0 = kill-switch legacy : worker inline, sans borne.
    # $RunBounded (optionnel) remplace le runner pour les tests unitaires --
    # les mocks Pester ne traversent pas la frontiere du job. Il recoit
    # (Worker, Folder, Timeout) et rend @{ TimedOut; Result }.
    param(
        [string]$FolderPath,
        [int]$TimeoutSeconds = 45,
        [scriptblock]$Probe,
        [scriptblock]$RunBounded
    )
    if ($Probe) {
        return (& $Probe $FolderPath)
    }
    $worker = {
        param($Folder)
        $sentinelPath = $null
        try {
            if (-not (Test-Path -LiteralPath $Folder)) {
                New-Item -ItemType Directory -Path $Folder -Force -ErrorAction Stop | Out-Null
            }
            $name = 'sentinel-{0}.tmp' -f ([guid]::NewGuid().ToString('N'))
            $sentinelPath = Join-Path $Folder $name
            $payload = 'gdrivefs-watchdog-write-probe'
            Set-Content -LiteralPath $sentinelPath -Value $payload -Encoding Ascii -ErrorAction Stop
            $readBack = Get-Content -LiteralPath $sentinelPath -ErrorAction Stop
            if ("$readBack" -ne $payload) {
                return @{ WriteOk = $false; Detail = 'readback-mismatch' }
            }
            return @{ WriteOk = $true; Detail = 'write+read+delete-ok' }
        } catch {
            return @{ WriteOk = $false; Detail = [string]$_.Exception.Message }
        } finally {
            # #4508 follow-up item 2 : la sentinelle ne fuit JAMAIS, meme si
            # la relecture echoue apres l'ecriture (le catch rendrait sans
            # passer par le Remove-Item du chemin heureux).
            if ($sentinelPath) {
                Remove-Item -LiteralPath $sentinelPath -Force -ErrorAction SilentlyContinue
            }
        }
    }
    if ($TimeoutSeconds -le 0) {
        return (& $worker $FolderPath)
    }
    if (-not $RunBounded) {
        $RunBounded = {
            param($W, $Folder, $Timeout)
            $job = Start-Job -ScriptBlock $W -ArgumentList $Folder
            $timedOut = $true
            $result  = $null
            try {
                $done = Wait-Job -Job $job -Timeout $Timeout
                if ($done) {
                    $timedOut = $false
                    $result = Receive-Job -Job $job -ErrorAction SilentlyContinue
                }
            } finally {
                Stop-Job -Job $job -ErrorAction SilentlyContinue
                Remove-Job -Job $job -Force -ErrorAction SilentlyContinue
            }
            return @{ TimedOut = $timedOut; Result = $result }
        }
    }
    $bounded = & $RunBounded $worker $FolderPath $TimeoutSeconds
    if ($bounded -and $bounded.TimedOut) {
        return @{ WriteOk = $false; TimedOut = $true; Detail = "write-probe-timeout-${TimeoutSeconds}s" }
    }
    if ($bounded -and $bounded.Result) {
        return $bounded.Result
    }
    return @{ WriteOk = $false; Detail = 'bounded-runner-returned-nothing' }
}

function Test-WritePendingEscalation {
    # #4508 follow-up item 3 : un write-pending re-emis a chaque poll sans
    # compteur ni canal survivant est une boucle muette -- "disque inutilisable"
    # doit ATTEINDRE le canal apres N polls consecutifs. Seuil <= 0 =
    # kill-switch (jamais d'escalade).
    param(
        [int]$Consecutive,
        [int]$Threshold
    )
    if ($Threshold -le 0) { return $false }
    return ($Consecutive -ge $Threshold)
}

function ConvertTo-WatchdogUtcOffset {
    # #4508 follow-up : normalise un horodatage du state JSON en DateTimeOffset
    # UTC. La charge utile de l'etat depend de l'hote qui lit le fichier :
    #   - Windows PowerShell 5.1 : les chaines restent des chaines (ISO 'o',
    #     offset conserve -- c'est ce que posent les branches d'ecriture avec
    #     (Get-Date).ToString('o')) ;
    #   - pwsh 7 (l'hote que resout install-gdrivefs-watchdog-schtask.ps1 via
    #     Get-Command pwsh) : ConvertFrom-Json AUTO-PARSE les dates ISO et perd
    #     l'offset ([datetime] converti en heure locale du siege).
    # Accepte donc : chaine ISO avec offset ; chaine sans offset (= heure
    # LOCALE, semantique de l'ancien [datetime]::Parse) ; [datetime] deja
    # auto-parse (Kind Local/Unspecified -> traite comme local, Utc -> direct).
    # Retourne $null si inconvertible -- l'appelant decide (fail-closed).
    param($Value)
    try {
        if ($null -eq $Value) { return $null }
        if ($Value -is [datetime]) {
            if ($Value.Kind -eq [DateTimeKind]::Utc) { return [DateTimeOffset]$Value }
            $local = [datetime]::SpecifyKind($Value, [DateTimeKind]::Local)
            return [DateTimeOffset]$local.ToUniversalTime()
        }
        if ($Value -is [DateTimeOffset]) { return $Value.ToUniversalTime() }
        $s = [string]$Value
        if ([string]::IsNullOrWhiteSpace($s)) { return $null }
        $dto = [DateTimeOffset]::MinValue
        if ([DateTimeOffset]::TryParse($s, [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::None, [ref]$dto)) {
            return $dto.ToUniversalTime()
        }
        # Repli culture courante : une valeur ecrite au format du siege
        # (stringify d'un [datetime] auto-parse par un garde inline ancien).
        if ([DateTimeOffset]::TryParse($s, [ref]$dto)) { return $dto.ToUniversalTime() }
        return $null
    } catch {
        return $null
    }
}

function Test-WriteVerdictCurrent {
    # #4508 follow-up : le verdict "repaired (write-verified)" est gagne UNE
    # fois par relance, pas un par poll. Sur un poll sain avec une relance
    # encore non verifiee, ce predicat decide s'il faut re-poser la sentinelle :
    #   $true  -> write_verified_at >= last_relaunch_attempt, verdict deja
    #             gagne, ne PAS re-sonder ;
    #   $false -> jamais verifie / verdict perime / valeur illisible ->
    #             re-sonder maintenant.
    # L'ancien garde inline comparait des wall-clocks locaux apres un
    # [string] + [datetime]::Parse : sous pwsh 7 (dates auto-parsees, offset
    # perdu) un ecart de fuseau ou une culture non round-trip-safe faisait
    # soit deraper le verdict, soit lever -> catch -> re-probe a CHAQUE poll
    # (rapport po-2025 31/10 : une ligne "repaired" par poll de 15 min).
    # Comparaison en instants UTC via ConvertTo-WatchdogUtcOffset ; tout
    # echec retombe sur $false, fail-closed comme l'ancien catch.
    param(
        $WriteVerifiedAt,
        $LastRelaunchAttempt
    )
    if (-not $WriteVerifiedAt)    { return $false }   # vieil etat : jamais verifie
    if (-not $LastRelaunchAttempt) { return $false }
    $verified = ConvertTo-WatchdogUtcOffset -Value $WriteVerifiedAt
    $attempt  = ConvertTo-WatchdogUtcOffset -Value $LastRelaunchAttempt
    if ($null -eq $verified -or $null -eq $attempt) { return $false }
    return ($verified -ge $attempt)
}

function Get-RepairEventVerdict {
    # Verdict d'evenement pour un cycle post-relance :
    #   'repaired'      -> processus vivant, C1 vivant, ecriture profonde OK
    #   'write-pending' -> processus vivant, C1 vivant, ecriture refusee
    #   'deferred'      -> processus ou C1 pas encore la : la fenetre de grace
    #                       (StartupGraceSeconds, #3466) garde le verdict
    # Un consommateur peut ainsi distinguer "processus revu" de "disque
    # utilisable" -- l'evenement 1000 repaired ne dit plus que la seconde.
    param(
        [bool]$ProcessAlive,
        [bool]$C1Live,
        $WriteResult
    )
    if (-not $ProcessAlive) { return 'deferred' }
    if (-not $C1Live) { return 'deferred' }
    if ($WriteResult -and $WriteResult.WriteOk) { return 'repaired' }
    return 'write-pending'
}

function Test-RelaunchCycleFailed {
    # #4508 sibling (ai-01, 04/11 18:23Z) : le jugement "le cycle de relance
    # a echoue" (A0.2, #3466) lisait last_relaunch_attempt SANS la garde
    # -is [datetime] que portent tous les autres lecteurs de dates d'etat.
    # Sous pwsh 7 le champ arrive en [datetime] auto-parse (offset perdu).
    # Le round-trip [string] + [datetime]::Parse est ASYMETRIQUE : mesure sur
    # l'hote schtask (pwsh 7.6.9, 05/11), [string] rend la forme INVARIANTE
    # (11/05/2026 01:02:03) quelle que soit la culture, alors que Parse suit
    # la culture du siege. Le jour du mois decidait donc laquelle des deux
    # fautes on commettait -- jamais la bonne :
    #   2026-11-05 (j=5)  -> fr-FR lit le 11 mai -> +178 j -> echec INVENTE
    #   2026-05-12 (j=12) -> fr-FR lit le  5 dec ->  -30 j -> echec RATE
    #   2026-11-25 (j=25) -> fr-FR jette (mois 25) -> verdict differe+gele
    # j > 12 ne peut pas etre lu a l'envers (le mois devient invalide, Parse
    # jette) : cette branche-la ne ment pas, elle se tait -- et le catch
    # annulait alors le verdict a CHAQUE poll, donc consecutive_relaunch_
    # failures ne montait jamais : ni cooldown, ni fast-poll, ni alerte
    # survivante. Les deux autres branches mentent, dans les deux sens.
    # Le predicat normalise par ConvertTo-WatchdogUtcOffset (#4547) : toute
    # charge lisible devient un instant UTC et la duree se mesure en
    # instants ; illisible -> $null -> verdict differe (meme semantique que
    # l'ancien catch), jamais de throw.
    param(
        $LastRelaunchAttempt,
        [DateTimeOffset]$Now,
        [int]$GraceSeconds
    )
    if (-not $LastRelaunchAttempt) { return $false }
    $attemptAt = ConvertTo-WatchdogUtcOffset -Value $LastRelaunchAttempt
    if ($null -eq $attemptAt)    { return $false }
    return (($Now - $attemptAt).TotalSeconds -ge $GraceSeconds)
}

function Test-CallerElevation {
    # #4843 critere 1 : la tache d'ai-01 tourne RunLevel HighestAvailable --
    # un Start-Process direct du binaire lui remet le jeton ADMIN (boucle de
    # mort WebView2, taskkill refuse depuis les lanes standards, mesure
    # 20/11). Rend $true si le processus appelant est eleve. Toute
    # determination impossible est traitee comme NON eleve (le chemin direct
    # reste alors lancable) -- jamais de throw.
    try {
        $identity  = [Security.Principal.WindowsIdentity]::GetCurrent()
        $principal = New-Object Security.Principal.WindowsPrincipal($identity)
        return [bool]$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch {
        return $false
    }
}

function Resolve-DriveLaunchMethod {
    # #4843 critere 1 : un appelant ELEVE delegue la relance au shell non
    # eleve de l'utilisateur (explorer.exe "<binaire>") -- l'enfant herite le
    # jeton de la session, pas le notre. Un appelant non eleve lance le
    # binaire directement. Rend @{ Method; FilePath; ArgumentList } pret
    # pour Start-Process. $env:WINDIR absent (CI non-Windows) : le chemin
    # explorer canonique garde le forme valide pour les tests de schema.
    param(
        [bool]$CallerElevated,
        [string]$BinaryPath
    )
    if ($CallerElevated) {
        $explorer = 'C:\Windows\explorer.exe'
        if ($env:WINDIR) { $explorer = Join-Path $env:WINDIR 'explorer.exe' }
        return @{
            Method       = 'explorer-delegated'
            FilePath     = $explorer
            ArgumentList = '"' + $BinaryPath + '"'
        }
    }
    return @{
        Method       = 'direct'
        FilePath     = $BinaryPath
        ArgumentList = '--startup_mode'
    }
}

function Test-NoSurvivingInstance {
    # #4843 critere 2 : DriveFS est mono-instance -- si un exemplaire survit
    # au kill (Stop-Process en echec, instance wedged), une relance a cote ne
    # sert a rien (instance saine parquee a cote d'une coincee, mesure 20/11).
    # Rend $true uniquement quand AUCUN processus survivant n'est fourni.
    param($SurvivingProcesses)
    if (-not $SurvivingProcesses) { return $true }
    return (@($SurvivingProcesses).Count -eq 0)
}

function New-WatchdogInstanceMutex {
    # #4843 critere 3 : PT5M (ExecutionTimeLimit) tue wscript mais laisse le
    # fils pwsh vivant -- IgnoreNew ne protege plus et TROIS watchdogs ont
    # tourne dans la meme seconde (mesure ai-01 20/11). Un mutex nomme fait
    # sortir immediatement le second exemplaire VIVANT.
    #   Acquired=$true  -> ce process tient le mutex (garder le handle pour
    #                      toute la duree du script ; le nom meurt avec le
    #                      dernier handle -- pas de fantome apres un kill) ;
    #   Acquired=$false + Note='held-by-live-instance' -> un autre exemplaire
    #                      vit : sortie immediate, une ligne de journal ;
    #   AbandonedMutexException -> le detenteur est MORT sans liberer : la
    #                      propriete nous est accordee, on continue.
    # Echec d'ouverture/d'attente : fail-OPEN (le watchdog doit tourner ;
    # deux exemplaires = le statu quo ante, zero watchdog = pire).
    # Hors Windows (CI) : fail-open, le garde ne s'applique pas.
    # Retour @{ Acquired; Note; Mutex } -- jamais de throw.
    param([string]$MutexName)
    if ($env:OS -ne 'Windows_NT') {
        return @{ Acquired = $true; Note = 'non-windows-fail-open'; Mutex = $null }
    }
    $createdNew = $false
    $mutex = $null
    try {
        $mutex = New-Object System.Threading.Mutex($false, $MutexName, [ref]$createdNew)
    } catch {
        return @{ Acquired = $true; Note = 'mutex-open-failed-fail-open'; Mutex = $null }
    }
    try {
        $held = $mutex.WaitOne(0)
    } catch [System.Threading.AbandonedMutexException] {
        return @{ Acquired = $true; Note = 'acquired-abandoned'; Mutex = $mutex }
    } catch {
        $mutex.Dispose()
        return @{ Acquired = $true; Note = 'mutex-wait-failed-fail-open'; Mutex = $null }
    }
    if ($held) {
        $note = 'created-new'
        if (-not $createdNew) { $note = 'acquired-existing' }
        return @{ Acquired = $true; Note = $note; Mutex = $mutex }
    }
    $mutex.Dispose()
    return @{ Acquired = $false; Note = 'held-by-live-instance'; Mutex = $null }
}

function Test-IsInLogonGrace {
    # #4843 critere 4 : Drive absent dans les premieres minutes apres le
    # logon = le demarrage automatique HKCU Run en cours, pas une panne
    # (relance elevee mesuree 50 s apres boot, ai-01 20/11). GraceSeconds
    # <= 0 = kill-switch : on juge toujours. LogonTime illisible/nul (hote
    # headless) -> pas de grace.
    param(
        [datetime]$Now,
        $LogonTime,
        [int]$GraceSeconds
    )
    if ($GraceSeconds -le 0) { return $false }
    if (-not $LogonTime)     { return $false }
    try {
        $ageSeconds = ($Now - [datetime]$LogonTime).TotalSeconds
    } catch {
        return $false
    }
    return ($ageSeconds -lt $GraceSeconds)
}

function Get-InteractiveLogonTime {
    # #4843 critere 4 : l'heure de logon de la session interactive = le
    # StartTime du PLUS VIEUX processus explorer.exe (le shell demarre avec
    # la session ; un redemarrage d'explorer ne rajeunit pas le plus vieux).
    # Rend $null si aucun explorer (hote headless / session 0) --
    # l'appelant en tire "pas de grace" via Test-IsInLogonGrace. Jamais de
    # throw.
    try {
        $explorers = @(Get-Process -Name 'explorer' -ErrorAction SilentlyContinue)
        if ($explorers.Count -eq 0) { return $null }
        return ($explorers | Measure-Object -Property StartTime -Minimum).Minimum
    } catch {
        return $null
    }
}
