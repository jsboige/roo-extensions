# Tests unitaires — healthcheck read-only de la chaine MCP (arbitrage #3495, option 1)
#
# Le livrable #3495 impose trois exigences (ai-01, arbitrage du 07/09 03:18Z) :
#   1. le silence doit etre distinguable de la sante (battement observable) ;
#   2. pas de bruit : une sonde non applicable est rapportee UNE fois puis se tait ;
#   3. read-only STRUCTUREL : "pas un flag qu'on peut retirer — le script ne doit
#      contenir AUCUN chemin de reparation".
#
# Ces tests verifient le contrat en statique (pattern worker-dirty-worktree-guard) :
# le (3) est garde contre la regression future — ajouter une ligne de reparation au
# healthcheck fait rougir la CI, pas seulement la review.
#
# Syntaxe Pester v5 — execute en CI par le job `unit-pester` (#3216) via
# scripts/testing/run-pester-tests.ps1. Assertions statiques sur le texte : fonctionne
# sur pwsh Windows ET Linux, sans node ni repo de test.
# Exception 1 : le Describe « publication reelle » EXECUTE la publication dans un fils
# powershell.exe 5.1 (node requis ; saute hors Windows ; en CI par marshall-scripts-pester,
# windows-latest).
# Exception 2 (#5154) : les Describes « couche 1b » EXECUTENT la vraie couche contre un
# serveur MCP factice (node requis ; sautent sans node — la condition est évaluée en
# BeforeDiscovery, parce que Pester fige -Skip à la découverte). Le second tourne le
# script entier et saute hors Windows.
#
# Usage:
#   pwsh -NoProfile -Command "Invoke-Pester -Path ./scripts/testing/unit/mcp-chain-healthcheck.Tests.ps1 -Output Detailed"

BeforeAll {
    $projectRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
    $healthcheckScript = Join-Path $projectRoot "scripts/mcp-watchdog/mcp-chain-healthcheck.ps1"
    $installScript = Join-Path $projectRoot "scripts/mcp-watchdog/install-mcp-chain-healthcheck-schtask.ps1"
    $script:hc = Get-Content $healthcheckScript -Raw
    $script:inst = Get-Content $installScript -Raw
    # Fenetre isolee du corps de Publish-HealthNote (Test-E2E contient legitiment
    # un header Authorization — la publication, elle, ne doit jamais en dependre).
    $fnPos = $script:hc.IndexOf('function Publish-HealthNote')
    $script:pubBody = ''
    if ($fnPos -ge 0) {
        $body = $script:hc.Substring($fnPos)
        $nextFn = $body.IndexOf("`nfunction ", 1)
        if ($nextFn -gt 0) { $body = $body.Substring(0, $nextFn) }
        $script:pubBody = $body
    }
    # #5154 : les Describes « couche 1b » executent la vraie couche et le vrai script
    # contre ce faux serveur MCP (node). Sa poignee repond TOUJOURS : ce qu'il reproduit
    # est un serveur qui demarre et cesse de repondre aux appels d'outil, pas un serveur
    # qui ne demarre pas.
    $script:healthcheckPath = $healthcheckScript
    $script:fakeRsmJs = @'
const fs = require('node:fs');
const { spawn } = require('node:child_process');
const mode = process.env.FAKE_RSM_MODE || 'answer';
const witness = process.env.FAKE_RSM_WITNESS || '';
// #5141: the real wrapper prints the vintage it serves on stderr; the probe reads it
// there to name the child when this build does not expose the child's pid.
process.stderr.write('[MCP-WRAPPER] Serving vintage: build-0000000000000000\n');
let buffer = '';
function send(msg) { process.stdout.write(JSON.stringify(msg) + '\n'); }
function note(line) { if (witness) { try { fs.appendFileSync(witness, line + '\n'); } catch (e) {} } }
process.stdin.setEncoding('utf8');
process.stdin.on('data', (chunk) => {
  buffer += chunk;
  let nl;
  while ((nl = buffer.indexOf('\n')) >= 0) {
    const raw = buffer.slice(0, nl).trim();
    buffer = buffer.slice(nl + 1);
    if (!raw) { continue; }
    let msg = null;
    try { msg = JSON.parse(raw); } catch (e) { continue; }
    if (!msg || typeof msg.method !== 'string') { continue; }
    note(msg.method);
    if (msg.method === 'initialize') {
      send({ jsonrpc: '2.0', id: msg.id, result: { protocolVersion: '2024-11-05', capabilities: { tools: {} }, serverInfo: { name: 'fake-rsm', version: '0.0.0' } } });
    } else if (msg.method === 'tools/list') {
      send({ jsonrpc: '2.0', id: msg.id, result: { tools: [{ name: 'roosync_diagnose' }] } });
    } else if (msg.method === 'tools/call') {
      if (mode === 'silent') {
        // Never answers tools/call, and says so. The wrapper writes 'alive'; a child it
        // spawns DETACHED writes 'kid'. Measured 08/12: a child spawned the ordinary way
        // dies with its Node parent (libuv job object), a detached one survives a
        // wrapper-only kill (5 'kid' lines, then 11, the child still alive). The layer
        // must therefore end the whole tree. The safety exits turn an ignored bound
        // into a failing test instead of an endless one.
        const kidCode = "const fs=require('node:fs');setInterval(()=>{try{fs.appendFileSync(process.env.FAKE_RSM_WITNESS,'kid\\n')}catch(e){}},500);setTimeout(()=>process.exit(0),60000)";
        const kid = spawn(process.execPath, ['-e', kidCode], { stdio: 'ignore', env: process.env, detached: true });
        // #5141: the real wrapper prints the CHILD's pid on stderr right after the
        // spawn; the probe reads it there (no process enumeration on its side) and
        // names the child process in the WARN. The pid also goes to the witness, so a
        // test can check that the WARN names THAT child.
        process.stderr.write('[MCP-WRAPPER] child server pid=' + kid.pid + ' path=' + (process.argv[1] || '') + '\n');
        note('kidpid:' + kid.pid);
        setInterval(() => note('alive'), 500);
        setTimeout(() => process.exit(0), 60000);
      } else if (mode === 'die') {
        process.exit(7);
      } else if (mode === 'refuse') {
        send({ jsonrpc: '2.0', id: msg.id, error: { code: -32602, message: 'invalid params (fake)' } });
      } else if (mode === 'iserror') {
        send({ jsonrpc: '2.0', id: msg.id, result: { isError: true, content: [{ type: 'text', text: 'probe boom' }] } });
      } else {
        send({ jsonrpc: '2.0', id: msg.id, result: { isError: false, content: [{ type: 'text', text: 'ok' }] } });
      }
    }
  }
});
'@
}

Describe "Healthcheck - read-only STRUCTUREL (exigence 3, arbitrage #3495)" {
    It "Ne doit contenir aucune invocation de reparation en debut de ligne executable" {
        # Les hints textuels ('cd ... && npm run build' apres Hint =) ne sont pas des
        # executions : ils ne figurent jamais en debut de ligne. Toute invocation
        # reelle de cmdlet de reparation/arret en debut de ligne fait rougir.
        $script:hc | Should -Not -Match '(?m)^\s*(Start-ScheduledTask|Stop-ScheduledTask|Unregister-ScheduledTask|Restart-Computer|Stop-Process|Remove-Item|Restart-Service|npm\s+run|npm\s+ci|git\s+(submodule|checkout|reset|clean)|docker\s|&\s+docker)\b'
    }

    It "Ne doit jamais INVOQUER le script d'auto-repair (meme en suggestion)" {
        # Exigence 3 = pas de chemin de reparation. #4897 (c) ajoute une LECTURE
        # seule : la derivee du -LogDir declare du watchdog (scripts mcp-watchdog
        # installes cote a cote, -File seul). Aucune invocation, aucun appel de
        # fonction de reparation ; seule la lecture du texte source est permise.
        $script:hc | Should -Not -Match '&\s*\S*mcp-chain-watchdog|Invoke-Command.*mcp-chain-watchdog|Start-Process.*mcp-chain-watchdog'
        $script:hc | Should -Not -Match '(?m)^\s*\.\s+\S*mcp-chain-watchdog'
        $script:hc | Should -Not -Match '(?m)^\s*(Start-ScheduledTask|Stop-ScheduledTask|Unregister-ScheduledTask|Restart-Service|Stop-Process)\b'
        # La seule reference autorisee est le Join-Path vers le texte source a lire.
        $script:hc | Should -Match "Join-Path \`$PSScriptRoot 'mcp-chain-watchdog\.ps1'"
    }

    It "Doit declarer le read-only structurel (commentaire de contrat)" {
        $script:hc | Should -Match 'NO repair path by construction'
    }
}

Describe "Healthcheck - battement observable (exigence 1)" {
    It "Doit definir le mode -Scheduled" {
        $script:hc | Should -Match '\[switch\]\$Scheduled'
    }

    It "Doit ecrire le fichier d'etat a CHAQUE tick (battement local par mtime)" {
        $script:hc | Should -Match 'timestamp\s+='
        $script:hc | Should -Match 'Write-HealthState -State \$tickState'
    }

    It "Doit definir un intervalle de battement (HeartbeatMinutes, defaut 1440 = recap quotidien, #5959)" {
        $script:hc | Should -Match '\[int\]\$HeartbeatMinutes\s*=\s*1440'
    }

    It "Doit publier un battement GREEN periodique (branche heartbeat)" {
        $script:hc | Should -Match "publishReason = 'heartbeat'"
    }

    It "La note periodique est un recapitulatif quotidien (#5959)" {
        # Le motif tolerate l'accent : le fichier du script est en UTF-8 BOM, le
        # texte porte l'accent, la comparaison doit passer sur les deux lectures.
        $script:hc | Should -Match 'r.capitulatif quotidien'
    }

    It "Les transitions d'etat restent publiees immediatement (#5959)" {
        $script:hc | Should -Match "publishReason = `"transition "
        $script:hc | Should -Match 'retour au GREEN'
    }
}

Describe "Healthcheck - sonde non applicable rapportee UNE fois (exigence 2)" {
    It "Doit marquer naReported et cesser de publier en NA" {
        $script:hc | Should -Match 'naReported'
        $script:hc | Should -Match 'if \(-not \$prevNA\)'
    }

    It "Les couches host doivent etre conditionnelles au marqueur host-of-bus (schtask MCP-Proxy-RSM)" {
        $script:hc | Should -Match 'MCP-Proxy-RSM'
        $script:hc | Should -Match 'Applicable\s*=\s*\$IsHostOfBus'
    }

    It "L'E2E sans bot .env doit etre N/A, pas FAIL (consumer sans bearer)" {
        $script:hc | Should -Match "no bot \.env on this machine"
    }
}

Describe "Healthcheck - portabilite consumer-side" {
    It "Les chemins du wrapper doivent etre resolus relativement au script (pas de D:\\ hardcode)" {
        $layerFn = [regex]::Match($script:hc, 'function Test-LocalWrapper[\s\S]*?\n\}')
        $layerFn.Value | Should -Not -Match "'D:\\"
        $layerFn.Value | Should -Match 'Join-Path \$RsmServerDir'
    }

    It "Le repo root doit etre resolu via PSScriptRoot" {
        $script:hc | Should -Match '\$RepoRoot = Split-Path \(Split-Path \$PSScriptRoot -Parent\) -Parent'
    }
}

Describe "Healthcheck - publication via le helper CLI (#5198 volet (a))" {
    It "Publie via rsm-dashboard-append.mjs — plus de spawn stdio de l'hote MCP" {
        # #5198 / #4131 item 1b, decision ai-01 07/12 16:01Z : le repli fichier d'abord
        # venait du budget marqueur de 3 s du chemin de requete MCP ; l'helper le lit
        # avec le budget du pool d'ecriture (15 s) avant la porte PG-primaire.
        $script:pubBody | Should -Match 'rsm-dashboard-append\.mjs'
        $script:pubBody | Should -Match "--machine"
        $script:pubBody | Should -Not -Match 'mcp-wrapper\.cjs'
        $script:pubBody | Should -Not -Match 'tools/call'
        $script:pubBody | Should -Not -Match 'ProcessStartInfo'
    }

    It "Le tag de niveau doit ouvrir la premiere ligne (gap 1 : l'helper derive le tag du contenu)" {
        # validateEscalationContent (dashboard-journal.mjs) : seul le premier [TAG] de la
        # premiere ligne devient le tag du journal ; il n'y a pas de --tags sur l'escalade.
        $script:pubBody | Should -Match '\$body = "\[\$Level\] \$Text"'
    }

    It "Publish-HealthNote ne doit contenir AUCUN header bearer (helper local, pas proxy HTTP)" {
        # Test-E2E contient legitiment un header Authorization (couche 4, probe du bus).
        $script:pubBody | Should -BeGreaterThan '' -Because 'fenetre Publish-HealthNote introuvable'
        $script:pubBody | Should -Not -Match 'Authorization|Bearer'
    }

    It "L'idempotence 15 min reste dans le script (gap 2 : l'helper genere son propre id)" {
        # / 900 = seau de 15 min ; l'id calcule ici est persiste en lastNoteId et un id
        # identique est un no-op — meme effondrement qu'avant (<= 4 notes rouges/h).
        $script:hc | Should -Match '/ 900'
        $script:hc | Should -Match 'healthcheck-\$env:COMPUTERNAME'
        $script:hc | Should -Match 'lastNoteId'
        $script:hc | Should -Match '-eq \$prevNoteId'
    }

    It "L'auteur machine|listener du helper est assume (gap 3) et documente" {
        # Le contrat #3761 du helper estampille <machine>|listener ; l'ancien appel
        # d'outil resolvait l'auteur depuis le repertoire courant. L'ecart est documente
        # en tete de Publish-HealthNote et la note reste identifiee par son marqueur.
        $script:hc | Should -Match 'AUTHOR — the helper stamps'
        $script:pubBody | Should -Match '\$env:COMPUTERNAME'
    }

    It "Le delai de publication doit couvrir une passe en ligne sans depasser le tick (5 min)" {
        $m = [regex]::Match($script:pubBody, '\[int\]\$TimeoutSec\s*=\s*(\d+)')
        $m.Success | Should -BeTrue -Because 'parametre TimeoutSec introuvable'
        [int]$m.Groups[1].Value | Should -BeGreaterOrEqual 180
        [int]$m.Groups[1].Value | Should -BeLessThan 270
    }

    It "La poignee du helper est lue au lancement, avant l'attente (ExitCode lisible sous Windows PowerShell 5.1)" {
        # Revue 6232550932 (PR #5209), point 2 — mesure web1 08/12 : sous Windows PowerShell
        # 5.1, le moteur de la tache (powershell.exe -File ... -Scheduled), l'ExitCode du
        # Process rendu par Start-Process -PassThru vaut $null tant que la poignee n'a pas
        # ete lue (7/7 sondes ; pwsh 7 repond dans tous les cas). Ok exige exit -eq 0 :
        # sans cette lecture, toute publication reussie etait jugee NON publiee. Garde statique
        # pour la CI ubuntu (pwsh 7, ou le defaut ne se reproduit pas) ; le Describe d'apres
        # execute la fonction sous 5.1.
        $fn = [regex]::Match($script:hc, '(?ms)^function Publish-HealthNote \{.*?^\}').Value
        $launch = $fn.IndexOf("Start-Process -FilePath 'node'")
        $handle = $fn.IndexOf('$proc.Handle')
        $wait   = $fn.IndexOf('$proc.WaitForExit(')
        $launch | Should -BeGreaterOrEqual 0 -Because 'lanceur du helper introuvable dans Publish-HealthNote'
        $handle | Should -BeGreaterThan $launch -Because 'la poignee se lit juste apres le lancement'
        $wait   | Should -BeGreaterThan $handle -Because 'la poignee est prise avant l attente, pas apres'
    }

    It "Les deux chemins passes au helper sont entre guillemets (une racine de depot a espace ne coupe pas l'argument)" {
        # Revue 6232550932, point 3 — mesure web1 08/12 (helper factice imprimant son argv) :
        # 5.1 comme 7 joignent -ArgumentList par des espaces sans rien citer ; sans
        # guillemets, un chemin du helper a espace est coupe (MODULE_NOT_FOUND).
        $script:pubBody | Should -Match '-ArgumentList @\(\(''"\{0\}"'' -f \$cliPath\), ''--machine'', \$env:COMPUTERNAME, ''--content-file'', \(''"\{0\}"'' -f \$noteFile\)\)'
    }
}

Describe "Healthcheck - verdict d'ecriture comptable (#5198 volet (b))" {
    It "Conserve le stderr de la publication dans outputs/mcp-watchdog/ (fichier borne)" {
        $script:hc | Should -Match 'note-stderr\.log'
        $script:hc | Should -Match 'note-stderr\.1\.log'
        $script:hc | Should -Match 'function Write-NoteStderr'
        # Le stderr n'est plus jete : il etait RedirectStandardError = $false avec le
        # commentaire « logs go nowhere » — la ligne qui rendait le repli invisible.
        $script:hc | Should -Not -Match 'logs go nowhere'
    }

    It "Un stderr conserve ne peut pas faire survivre un mot de passe de DSN" {
        # Mesure 08/12 : le store masque son DSN (***), mais le fichier garde devient un
        # nouveau lieu de fuite s'il ne masque pas lui-meme la forme user:password@.
        $script:hc | Should -Match ([regex]::Escape('$1***@'))
    }

    It "Journalise le verdict de l'ecriture (chemin, PG, verrou, miroir)" {
        $script:pubBody | Should -Match 'pgSynced'
        $script:pubBody | Should -Match 'unserialized'
        $script:pubBody | Should -Match 'gdriveDegraded'
        $script:pubBody | Should -Match 'base='
    }

    It "Le journal du tick distingue publie / non publie, verdict joints" {
        $script:hc | Should -Match 'note posted \(\$publishReason\) — \$\(\$res\.Verdict\)'
        $script:hc | Should -Match 'note NOT posted \(\$publishReason\) — \$\(\$res\.Verdict\)'
    }
}

BeforeDiscovery {
    # Evalue a la DECOUVERTE : -Skip le lit avant tout BeforeAll (Pester fige -Skip la ;
    # un drapeau pose dans BeforeAll laisserait le It ignore pour de bon).
    # node : les deux Describes « couche 1b » parlent a un faux serveur MCP ecrit en node.
    # host-of-bus : la, le tick entier interrogerait le VRAI bus (couches 2-3).
    $nodeAtDiscovery = [bool](Get-Command node -ErrorAction SilentlyContinue)
    $hostOfBusAtDiscovery = $false
    if ($env:OS -eq 'Windows_NT') {
        $hostOfBusAtDiscovery = [bool](Get-ScheduledTask -TaskName 'MCP-Proxy-RSM' -ErrorAction SilentlyContinue)
    }
}

Describe "Healthcheck - couche 1b : la sonde fait un vrai appel d'outil (#5154)" {
    # Defaut mesure sur web1 le 04/12 : pendant ~3 h le serveur a repondu a initialize
    # et a tools/list, et a aucun tools/call. La couche 1 s'arrete a tools/list : les
    # quatre couches sont restees vertes pendant la panne. La couche 1b est l'appel qui
    # manquait ; ces Its gardent son contrat.
    It "La couche 1b est declaree apres la couche 1, exige la couche 1, et sa borne est ToolCallTimeoutSec (defaut 60)" {
        $script:hc | Should -Match '\[int\]\$ToolCallTimeoutSec\s*=\s*60'
        $script:hc | Should -Match 'Id = ''1b''; Label = ''1b\. Local wrapper tool call''; Applicable = \$true;\s+Test = \{ Test-LocalWrapperToolCall -TimeoutSec \$ToolCallTimeoutSec \}; Requires = ''1'' \}'
        $script:hc.IndexOf("Id = '1b';") | Should -BeGreaterThan $script:hc.IndexOf("Id = '1';")
    }

    It "L'attente de la reponse est bornee : chaque ligne attend au plus le budget restant, puis le processus est tue" {
        # Sans cette borne, un serveur fige suspend le tick jusqu'a la limite de la tache.
        $fn = [regex]::Match($script:hc, '(?ms)^function Test-LocalWrapperToolCall \{.*?^\}').Value
        $fn | Should -Not -BeNullOrEmpty -Because 'fonction Test-LocalWrapperToolCall introuvable dans le script sous test'
        $fn | Should -Match '\$readTask = \$proc\.StandardOutput\.ReadLineAsync\(\)'
        $fn | Should -Match 'if \(-not \$readTask\.Wait\(\$left\)\) \{ \$timedOut = \$true; break \}'
        $fn | Should -Match 'Stop-WrapperTree -Process \$proc -GraceMs \$graceMs'
    }

    It "L'arret force termine l'arbre du processus que la couche a lance — et rien d'autre" {
        # mcp-wrapper.cjs fait tourner le serveur en ENFANT. Mesure 08/12 : un enfant
        # detache survit a la mort de son parent Node, un enfant ordinaire non. L'arret
        # force vise donc l'arbre — et seulement l'arbre que la couche a lance : aucun
        # PID n'est cherche ni devine.
        $fn = [regex]::Match($script:hc, '(?ms)^function Stop-WrapperTree \{(.*?)^\}').Groups[1].Value
        $fn | Should -Not -BeNullOrEmpty -Because 'fonction Stop-WrapperTree introuvable dans le script sous test'
        $fn | Should -Match 'param\(\[System\.Diagnostics\.Process\]\$Process, \[int\]\$GraceMs'
        $fn | Should -Match 'taskkill\.exe /PID \$Process\.Id /T /F'
        $fn | Should -Match '\$Process\.Kill\(\$true\)'
        $script:hc | Should -Not -Match 'Stop-Process|Get-Process|Get-CimInstance|Win32_Process|wmic'
        ([regex]::Matches($script:hc, 'taskkill\.exe')).Count | Should -Be 1 -Because 'un seul point d arret force, vise par le handle de la couche'
    }

    It "La borne garde le pire tick sous la limite de 5 min de la tache (MultipleInstances IgnoreNew)" {
        # Un tick qui deborde n'est pas relaye par le suivant : il ne laisse qu'un
        # battement arrete. 40 s restent aux couches 1 a 4 (25 s budgetes en tete du
        # script) et a la marge : lever l'une des deux bornes sans refaire le calcul
        # fait rougir ici.
        $limit = [regex]::Match($script:inst, '-ExecutionTimeLimit \(New-TimeSpan -Minutes (\d+)\)')
        $call  = [regex]::Match($script:hc, '\[int\]\$ToolCallTimeoutSec\s*=\s*(\d+)')
        $pub   = [regex]::Match($script:pubBody, '\[int\]\$TimeoutSec\s*=\s*(\d+)')
        $limit.Success | Should -BeTrue -Because "limite d execution introuvable dans le script d installation"
        $call.Success  | Should -BeTrue -Because 'parametre ToolCallTimeoutSec introuvable'
        $pub.Success   | Should -BeTrue -Because 'parametre TimeoutSec de Publish-HealthNote introuvable'
        ([int]$call.Groups[1].Value + [int]$pub.Groups[1].Value) | Should -BeLessOrEqual (([int]$limit.Groups[1].Value * 60) - 40) -Because 'appel d outil + publication doivent laisser 40 s aux autres couches et a la marge'
        $script:inst | Should -Match '-MultipleInstances IgnoreNew'
    }
}

Describe "Healthcheck - couche 1b contre un serveur factice : la vraie couche, extraite du script (#5154)" {
    # Ces Its EXECUTENT la vraie Test-LocalWrapperToolCall — extraite verbatim du script
    # sous test, rien de recopie — dans le processus de test, contre un faux wrapper RSM
    # en node dont FAKE_RSM_MODE decide du sort de tools/call. La poignee repond
    # toujours : seul l'appel d'outil change.
    BeforeAll {
        # Seul le CORPS est extrait : le texte reconnu commence par « function NAME { ».
        # #5141 : les deux aides qui nomment l'enfant (stderr du wrapper) voyagent avec
        # la couche — elle les appelle.
        foreach ($name in 'Stop-WrapperTree', 'Read-WrapperStderr', 'Get-WrapperChildInfo', 'Test-LocalWrapperToolCall') {
            $m = [regex]::Match($script:hc, "(?ms)^function $name \{(.*?)^\}")
            if (-not $m.Success) { throw "function $name introuvable dans le script sous test" }
            Set-Item "function:script:$name" -Value ([scriptblock]::Create($m.Groups[1].Value))
        }

        $serverDir = Join-Path $TestDrive 'fake rsm'
        New-Item -ItemType Directory -Path $serverDir -Force | Out-Null
        [System.IO.File]::WriteAllText((Join-Path $serverDir 'mcp-wrapper.cjs'), $script:fakeRsmJs, [System.Text.UTF8Encoding]::new($false))
        $script:RsmServerDir = $serverDir
        $script:l1bSeq = 0

        function script:Invoke-Layer1b {
            param([string]$Mode, [int]$TimeoutSec = 30)
            $script:l1bSeq++
            $witness = Join-Path $TestDrive ("l1b-witness-$Mode-$($script:l1bSeq).txt")
            $env:FAKE_RSM_MODE = $Mode
            $env:FAKE_RSM_WITNESS = $witness
            $sw = [System.Diagnostics.Stopwatch]::StartNew()
            $r = Test-LocalWrapperToolCall -TimeoutSec $TimeoutSec
            $sw.Stop()
            $seen = @()
            # 'kidpid:*' (#5141) temoigne du pid de l'enfant : ce n'est pas une methode
            # vue par la couche, le temoin du tick le lit a part.
            if (Test-Path -LiteralPath $witness) { $seen = @(Get-Content -LiteralPath $witness | Where-Object { $_ -and $_ -ne 'alive' -and $_ -ne 'kid' -and $_ -notlike 'kidpid:*' }) }
            [pscustomobject]@{ Ok = $r.Ok; Detail = $r.Detail; ElapsedMs = [int]$sw.ElapsedMilliseconds; Seen = $seen; Witness = $witness }
        }

        function script:Get-Beats {
            param([string]$Witness, [string]$Kind)
            @(Get-Content -LiteralPath $Witness | Where-Object { $_ -eq $Kind }).Count
        }
    }

    AfterAll {
        foreach ($name in 'FAKE_RSM_MODE', 'FAKE_RSM_WITNESS') {
            [Environment]::SetEnvironmentVariable($name, $null, 'Process')
        }
    }

    It "Un serveur qui repond a la poignee puis se tait sur tools/call est ROUGE : le delai est nomme, et la borne respectee" -Skip:(-not $nodeAtDiscovery) {
        $r = Invoke-Layer1b -Mode 'silent' -TimeoutSec 3
        $r.Ok | Should -BeFalse -Because $r.Detail
        $r.Detail | Should -Match 'no tools/call response within 3 s'
        $r.Detail | Should -Not -Match 'exited before answering' -Because 'un serveur fige qui a ete tue n est pas un serveur mort'
        $r.ElapsedMs | Should -BeGreaterOrEqual 2500 -Because 'la borne a ete attendue'
        $r.ElapsedMs | Should -BeLessThan 30000 -Because "la borne doit etre respectee : la couche a mis $($r.ElapsedMs) ms"
        # La couche a bien DEMANDE l'appel : le silence est celui du serveur.
        $r.Seen | Should -Be @('initialize', 'notifications/initialized', 'tools/call')
        # Et tout l'arbre est tue : une sonde qui laisserait un hote fige par tick en
        # accumulerait un toutes les 5 min. Le faux wrapper signale sa vie toutes les
        # 500 ms, et son enfant signale la sienne ; plus rien ne doit s'ecrire apres la
        # borne — un kill du wrapper seul laisse l'enfant orphelin.
        $alive = Get-Beats -Witness $r.Witness -Kind 'alive'
        $kid   = Get-Beats -Witness $r.Witness -Kind 'kid'
        $alive | Should -BeGreaterThan 0 -Because 'le faux wrapper doit temoigner qu il vivait pendant la borne'
        $kid   | Should -BeGreaterThan 0 -Because 'l enfant du faux wrapper doit temoigner qu il vivait pendant la borne'
        Start-Sleep -Milliseconds 1500
        Get-Beats -Witness $r.Witness -Kind 'alive' | Should -Be $alive -Because 'le wrapper doit etre tue a la fin de la borne'
        Get-Beats -Witness $r.Witness -Kind 'kid'   | Should -Be $kid   -Because 'l enfant du wrapper doit mourir avec lui'
    }

    It "Un serveur qui repond a tools/call est VERT — la couche ne rouge pas par construction" -Skip:(-not $nodeAtDiscovery) {
        $r = Invoke-Layer1b -Mode 'answer' -TimeoutSec 30
        $r.Ok | Should -BeTrue -Because $r.Detail
        $r.Detail | Should -Match '^tools/call roosync_diagnose answered in \d+ ms$'
    }

    It "Un resultat isError est ROUGE et cite le contenu rendu" -Skip:(-not $nodeAtDiscovery) {
        $r = Invoke-Layer1b -Mode 'iserror' -TimeoutSec 30
        $r.Ok | Should -BeFalse -Because $r.Detail
        $r.Detail | Should -Match 'tools/call roosync_diagnose answered isError in \d+ ms: probe boom$'
    }

    It "Une reponse JSON-RPC en erreur est ROUGE et cite le code" -Skip:(-not $nodeAtDiscovery) {
        $r = Invoke-Layer1b -Mode 'refuse' -TimeoutSec 30
        $r.Ok | Should -BeFalse -Because $r.Detail
        $r.Detail | Should -Match 'tools/call roosync_diagnose refused: -32602 invalid params'
    }

    It "Un serveur qui meurt entre la poignee et l'appel est ROUGE, sans etre confondu avec le silence" -Skip:(-not $nodeAtDiscovery) {
        $r = Invoke-Layer1b -Mode 'die' -TimeoutSec 30
        $r.Ok | Should -BeFalse -Because $r.Detail
        $r.Detail | Should -Match 'server exited before answering \(exit=7\) tools/call'
        $r.Detail | Should -Not -Match 'no tools/call response within'
    }

    It "Un stderr qui reste ouvert ne bloque pas le tick : la lecture rend la main a sa borne de 3 s (#5141)" -Skip:(-not $nodeAtDiscovery) {
        # Un processus qui garde le tube ouvert 12 s : sans la borne, la lecture
        # n'aurait rendu la main qu'a sa mort.
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = 'node'
        $psi.Arguments = '-e "setTimeout(function(){},12000)"'
        $psi.UseShellExecute = $false
        $psi.RedirectStandardError = $true
        $psi.CreateNoWindow = $true
        $holder = [System.Diagnostics.Process]::Start($psi)
        try {
            $task = $holder.StandardError.ReadToEndAsync()
            $sw = [System.Diagnostics.Stopwatch]::StartNew()
            Read-WrapperStderr -Task $task | Should -BeExactly ''
            $sw.ElapsedMilliseconds | Should -BeGreaterThan 2500 -Because 'la borne a ete attendue'
            $sw.ElapsedMilliseconds | Should -BeLessThan 8000 -Because 'la borne est de 3 s'
        } finally {
            if (-not $holder.HasExited) { $holder.Kill() }
        }
    }
}

Describe "Healthcheck - couche 1b, tick entier : un RSM fige ne reste pas vert (#5154)" {
    # Le script ENTIER, copie tel quel dans un depot factice (chemin a espace, rien du
    # vrai checkout), tourne dans un fils powershell.exe 5.1 — le moteur de la tache
    # planifiee — contre le faux serveur et un faux helper de publication qui ecrit la
    # note qu'il a recue. Aucune note ne part : le helper factice ne connait aucun store.
    # Saute sans node, hors Windows, et sur un siege host-of-bus (couches 2-3 : vrai bus).
    BeforeAll {
        $script:fxServerDir = Join-Path $TestDrive 'tick repo with space\mcps\internal\servers\roo-state-manager'
        $script:fxScriptDir = Join-Path $TestDrive 'tick repo with space\scripts\mcp-watchdog'
        $vintage = 'build-0000000000000000'
        New-Item -ItemType Directory -Path $script:fxScriptDir, (Join-Path $script:fxServerDir 'scripts'), (Join-Path $script:fxServerDir $vintage) -Force | Out-Null
        Copy-Item -LiteralPath $script:healthcheckPath -Destination (Join-Path $script:fxScriptDir 'mcp-chain-healthcheck.ps1')
        # Le faux serveur vit ici aussi : couche 1 (poignee) et 1b (appel) le traversent.
        $script:fxWrapperPath = Join-Path $script:fxServerDir 'mcp-wrapper.cjs'
        [System.IO.File]::WriteAllText($script:fxWrapperPath, $script:fakeRsmJs, [System.Text.UTF8Encoding]::new($false))
        [System.IO.File]::WriteAllText((Join-Path $script:fxServerDir 'build-current'), "$vintage`n", [System.Text.UTF8Encoding]::new($false))
        [System.IO.File]::WriteAllText((Join-Path $script:fxServerDir "$vintage\index.js"), '// fixture', [System.Text.UTF8Encoding]::new($false))
        $helperJs = @'
import fs from 'node:fs';
// Writes down what reached the helper: its argv and the payload it was asked to post.
const i = process.argv.indexOf('--content-file');
let read = 'absent';
if (i > 0) { try { read = fs.readFileSync(process.argv[i + 1], 'utf8'); } catch (e) { read = 'ERR ' + e.code; } }
fs.writeFileSync(process.env.PROBE_WITNESS, JSON.stringify({ argv: process.argv.slice(2), read }));
fs.writeSync(1, JSON.stringify({ ok: true, base: 'fixture', pgSynced: true, unserialized: false }) + '\n');
process.exit(Number(process.env.PROBE_HELPER_EXIT || '0'));
'@
        [System.IO.File]::WriteAllText((Join-Path $script:fxServerDir 'scripts\rsm-dashboard-append.mjs'), $helperJs, [System.Text.UTF8Encoding]::new($false))

        $refreshJs = "console.log(process.env.FAKE_REFRESH_LINE || 'ws-refresh disabled'); process.exitCode = Number(process.env.FAKE_REFRESH_EXIT || '0');"
        [System.IO.File]::WriteAllText((Join-Path $script:fxServerDir 'scripts\probe-ws-refresh.mjs'), $refreshJs, [System.Text.UTF8Encoding]::new($false))

        function script:Invoke-HealthcheckTick {
            param([string]$Mode, [int]$ToolCallTimeoutSec, [string]$Name, [switch]$WithoutWrapper, [string]$StateFile)
            if ($WithoutWrapper) {
                # Le wrapper est mis a cote, puis remis en place : le depot factice sert
                # a nouveau au It suivant.
                Rename-Item -LiteralPath $script:fxWrapperPath -NewName 'mcp-wrapper.cjs.aside'
            }
            try {
                $env:FAKE_RSM_MODE = $Mode
                # #5141 : le faux serveur temoigne (pid de l'enfant qu il spawn) — le
                # WARN doit nommer CET enfant-la.
                $env:FAKE_RSM_WITNESS = Join-Path $TestDrive "fake-witness-$Name.txt"
                $env:PROBE_WITNESS = Join-Path $TestDrive "helper-witness-$Name.json"
                $env:PROBE_HELPER_EXIT = '0'
                $state = if ($StateFile) { $StateFile } else { Join-Path $TestDrive 'tick repo with space\outputs\mcp-watchdog\healthcheck-state.json' }
                $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $script:fxScriptDir 'mcp-chain-healthcheck.ps1') `
                    -BotEnvFile (Join-Path $TestDrive 'tick repo with space\no-bot.env') -SkipE2E -Scheduled `
                    -StateFile $state -ToolCallTimeoutSec $ToolCallTimeoutSec 2>&1 | Out-String
                $code = $LASTEXITCODE
                # -Encoding utf8 : la note porte des accents, et 5.1 lit sinon en ANSI.
                $st = $null
                if (Test-Path -LiteralPath $state) { $st = Get-Content -LiteralPath $state -Raw -Encoding utf8 | ConvertFrom-Json }
                $seen = $null
                if (Test-Path -LiteralPath $env:PROBE_WITNESS) { $seen = Get-Content -LiteralPath $env:PROBE_WITNESS -Raw -Encoding utf8 | ConvertFrom-Json }
                $fakeSeen = @()
                if (Test-Path -LiteralPath $env:FAKE_RSM_WITNESS) { $fakeSeen = @(Get-Content -LiteralPath $env:FAKE_RSM_WITNESS | Where-Object { $_ }) }
                if ($null -eq $st) { throw "le tick n'a pas ecrit son fichier d'etat : $out" }
                [pscustomobject]@{ ExitCode = $code; State = $st; Seen = $seen; FakeSeen = $fakeSeen; Output = $out.Trim() }
            } finally {
                if ($WithoutWrapper) {
                    Rename-Item -LiteralPath "$($script:fxWrapperPath).aside" -NewName 'mcp-wrapper.cjs'
                }
            }
        }

        function script:Get-TickPair {
            # Lancés une seule fois, depuis les Its (jamais depuis BeforeAll : hors
            # Windows le Describe est ignoré, et powershell.exe n'y existe pas). Deux
            # ticks sur le MEME fichier d'etat : GREEN d'abord (le serveur repond),
            # puis RED (il ne repond plus a l'appel d'outil) — la transition est publiee.
            if ($null -eq $script:tickRed) {
                $script:tickGreen = Invoke-HealthcheckTick -Mode 'answer'  -ToolCallTimeoutSec 30 -Name 'green'
                $script:tickRed   = Invoke-HealthcheckTick -Mode 'silent' -ToolCallTimeoutSec 3  -Name 'red'
            }
        }
    }

    AfterAll {
        foreach ($name in 'FAKE_RSM_MODE', 'FAKE_RSM_WITNESS', 'PROBE_WITNESS', 'PROBE_HELPER_EXIT') {
            [Environment]::SetEnvironmentVariable($name, $null, 'Process')
        }
    }

    It "manual mode prioritizes a failed layer over undetermined ws-refresh" -Skip:(-not $nodeAtDiscovery -or $env:OS -ne 'Windows_NT' -or $hostOfBusAtDiscovery) {
        try {
            $env:FAKE_REFRESH_LINE = 'ws-refresh incomplete-config'
            $env:FAKE_REFRESH_EXIT = '3'
            Rename-Item -LiteralPath $script:fxWrapperPath -NewName 'mcp-wrapper.cjs.aside'
            $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $script:fxScriptDir 'mcp-chain-healthcheck.ps1') -SkipE2E 2>&1 | Out-String
            $LASTEXITCODE | Should -Be 1 -Because $out
            $out | Should -Match 'layer\(s\) failed'
        } finally {
            Rename-Item -LiteralPath "$($script:fxWrapperPath).aside" -NewName 'mcp-wrapper.cjs'
            Remove-Item Env:FAKE_REFRESH_LINE, Env:FAKE_REFRESH_EXIT -ErrorAction SilentlyContinue
        }
    }

    It "ws-refresh exit 2 makes the tick RED and carries the probe line" -Skip:(-not $nodeAtDiscovery -or $env:OS -ne 'Windows_NT' -or $hostOfBusAtDiscovery) {
        try {
            $env:FAKE_REFRESH_LINE = 'ws-refresh no-lease'
            $env:FAKE_REFRESH_EXIT = '2'
            $tick = Invoke-HealthcheckTick -Mode 'answer' -ToolCallTimeoutSec 30 -Name 'refresh-red' -StateFile (Join-Path $TestDrive 'refresh-red.json')
            $tick.ExitCode | Should -Be 1
            $tick.State.status | Should -Be 'RED'
            $tick.Seen.read | Should -Match 'ws-refresh no-lease'
        } finally { Remove-Item Env:FAKE_REFRESH_LINE, Env:FAKE_REFRESH_EXIT -ErrorAction SilentlyContinue }
    }

    It "ws-refresh exit 3 makes the tick undetermined rather than green" -Skip:(-not $nodeAtDiscovery -or $env:OS -ne 'Windows_NT' -or $hostOfBusAtDiscovery) {
        try {
            $env:FAKE_REFRESH_LINE = 'ws-refresh incomplete-config'
            $env:FAKE_REFRESH_EXIT = '3'
            $tick = Invoke-HealthcheckTick -Mode 'answer' -ToolCallTimeoutSec 30 -Name 'refresh-unknown' -StateFile (Join-Path $TestDrive 'refresh-unknown.json')
            $tick.ExitCode | Should -Be 3
            $tick.State.status | Should -Be 'UNDETERMINED'
            $tick.Seen.read | Should -Match 'ws-refresh incomplete-config'
        } finally { Remove-Item Env:FAKE_REFRESH_LINE, Env:FAKE_REFRESH_EXIT -ErrorAction SilentlyContinue }
    }

    It "a ws-refresh that stays undetermined is said once, then at the pace of the daily recap" -Skip:(-not $nodeAtDiscovery -or $env:OS -ne 'Windows_NT' -or $hostOfBusAtDiscovery) {
        try {
            $env:FAKE_REFRESH_LINE = 'ws-refresh incomplete-config'
            $env:FAKE_REFRESH_EXIT = '3'
            $stateFile = Join-Path $TestDrive 'refresh-stays.json'
            $first = Invoke-HealthcheckTick -Mode 'answer' -ToolCallTimeoutSec 30 -Name 'refresh-stays-1' -StateFile $stateFile
            $first.Seen.read | Should -Match 'ws-refresh incomplete-config' -Because 'the first tick says it'

            $second = Invoke-HealthcheckTick -Mode 'answer' -ToolCallTimeoutSec 30 -Name 'refresh-stays-2' -StateFile $stateFile
            $second.State.status | Should -Be 'UNDETERMINED'
            $second.ExitCode | Should -Be 3
            $second.Seen | Should -BeNullOrEmpty -Because 'nothing changed since the previous tick: the state file carries it, not the dashboard'

            # A day later, by its own clock: the last note is old, the recap is due.
            $aged = Get-Content -LiteralPath $stateFile -Raw -Encoding utf8 | ConvertFrom-Json
            $aged.lastNoteTs = 0
            [System.IO.File]::WriteAllText($stateFile, ($aged | ConvertTo-Json -Depth 5), [System.Text.UTF8Encoding]::new($false))
            $third = Invoke-HealthcheckTick -Mode 'answer' -ToolCallTimeoutSec 30 -Name 'refresh-stays-3' -StateFile $stateFile
            $third.Seen.read | Should -Match 'mesure indeterminee' -Because 'the daily recap never reads GREEN over a missing measure'
        } finally { Remove-Item Env:FAKE_REFRESH_LINE, Env:FAKE_REFRESH_EXIT -ErrorAction SilentlyContinue }
    }

    It "Le serveur repond a l'appel d'outil : tick GREEN, exit 0, la couche 1b compte parmi les couches OK" -Skip:(-not $nodeAtDiscovery -or $env:OS -ne 'Windows_NT' -or $hostOfBusAtDiscovery) {
        $engine = (& powershell.exe -NoProfile -Command '$PSVersionTable.PSVersion.ToString()' | Out-String).Trim()
        $engine | Should -Match '^5\.1' -Because "ce It ne prouve quelque chose que sous le moteur de la tache (moteur du fils : $engine)"
        Get-TickPair
        $script:tickGreen.Seen.read | Should -Match '^\[INFO\] \[mcp-chain-healthcheck\] ' -Because "premier tick : une note INFO part : $($script:tickGreen.Output)"
        $script:tickGreen.ExitCode | Should -Be 0 -Because $script:tickGreen.Output
        $script:tickGreen.State.status | Should -Be 'GREEN'
        @($script:tickGreen.State.layers | Where-Object { $_.layer -eq '1. Local wrapper' })[0].status | Should -Be 'OK'
        $row = @($script:tickGreen.State.layers | Where-Object { $_.layer -eq '1b. Local wrapper tool call' })[0]
        $row.status | Should -Be 'OK' -Because $row.detail
        $row.detail | Should -Match '^tools/call roosync_diagnose answered in \d+ ms$'
    }

    It "Le serveur repond a la poignee puis se tait sur tools/call : tick ROUGE (exit 1) — la couche 1 reste OK, la 1b est la seule en FAIL" -Skip:(-not $nodeAtDiscovery -or $env:OS -ne 'Windows_NT' -or $hostOfBusAtDiscovery) {
        Get-TickPair
        $script:tickRed.ExitCode | Should -Be 1 -Because $script:tickRed.Output
        $script:tickRed.State.status | Should -Be 'RED'
        $rows = @($script:tickRed.State.layers)
        # La couche 1 est VERTE dans la panne que reproduit ce It : c'est exactement le
        # defaut — elle seule ne voyait rien.
        @($rows | Where-Object { $_.layer -eq '1. Local wrapper' })[0].status | Should -Be 'OK'
        $row = @($rows | Where-Object { $_.layer -eq '1b. Local wrapper tool call' })[0]
        $row | Should -Not -BeNullOrEmpty -Because $script:tickRed.Output
        $row.status | Should -Be 'FAIL'
        $row.detail | Should -Match 'no tools/call response within 3 s'
        @($rows | Where-Object { $_.status -eq 'FAIL' } | ForEach-Object { $_.layer }) | Should -Be @('1b. Local wrapper tool call')
    }

    It "Le PREMIER echec consecutif de la sonde profonde ne publie AUCUNE note : une panne transitoire ne sonne pas (#5141)" -Skip:(-not $nodeAtDiscovery -or $env:OS -ne 'Windows_NT' -or $hostOfBusAtDiscovery) {
        Get-TickPair
        # Le TICK est ROUGE des le premier echec (#5154 : une panne ne reste pas verte),
        # mais la NOTE attend : le WARN part au 2e echec consecutif (decision ai-01,
        # 23/12). L 'echec est trace dans le journal du tick et dans l 'etat.
        $script:tickRed.ExitCode | Should -Be 1 -Because $script:tickRed.Output
        $script:tickRed.State.status | Should -Be 'RED'
        $script:tickRed.State.layer1bStreak | Should -Be 1 -Because "l etat doit porter la serie : $($script:tickRed.State | ConvertTo-Json -Compress)"
        $script:tickRed.Seen | Should -BeNullOrEmpty -Because "le helper factice a recu une note au 1er echec : $($script:tickRed.Seen.read)"
    }

    It "Le DEUXIEME echec consecutif publie le WARN, qui NOMME l'enfant (son pid) et compte les echecs (#5141)" -Skip:(-not $nodeAtDiscovery -or $env:OS -ne 'Windows_NT' -or $hostOfBusAtDiscovery) {
        # Deux ticks sur le MEME fichier d'etat : la serie continue, le WARN part.
        # C'est le critere de fermeture de #5141 : un enfant qui repond a tools/list et
        # jamais a tools/call est vu AU SECOND PASSAGE.
        $state = Join-Path $TestDrive 'tick repo with space\outputs\mcp-watchdog\streak-state.json'
        # L 'etat est amorcee comme apres des ticks verts (firstRunDone, GREEN) : le
        # 1er tick tombe alors sur la branche « transition », le 2e sur « ongoing red ».
        $stateDir = Split-Path $state -Parent
        if (-not (Test-Path -LiteralPath $stateDir)) { New-Item -ItemType Directory -Path $stateDir -Force | Out-Null }
        [System.IO.File]::WriteAllText($state, (@{
            timestamp = ''; status = 'GREEN'; hostOfBus = $false; layers = @()
            firstRunDone = $true; naReported = $false; lastNoteTs = 0; lastNoteId = ''
            prevStatus = 'GREEN'; layer1bStreak = 0
        } | ConvertTo-Json -Depth 4), [System.Text.UTF8Encoding]::new($false))

        $first  = Invoke-HealthcheckTick -Mode 'silent' -ToolCallTimeoutSec 3 -Name 'streak1' -StateFile $state
        $second = Invoke-HealthcheckTick -Mode 'silent' -ToolCallTimeoutSec 3 -Name 'streak2' -StateFile $state

        $first.ExitCode | Should -Be 1 -Because $first.Output
        $first.State.layer1bStreak | Should -Be 1
        $first.Seen | Should -BeNullOrEmpty -Because "une note est partie au 1er echec : $($first.Seen.read)"

        $second.ExitCode | Should -Be 1 -Because $second.Output
        $second.State.status | Should -Be 'RED'
        $second.State.layer1bStreak | Should -Be 2
        $note = $second.Seen.read
        $note | Should -Not -BeNullOrEmpty -Because "le helper factice n a rien recu : $($second.Output)"
        $note | Should -Match '^\[WARN\] \[mcp-chain-healthcheck\]'
        $note | Should -Match 'Couches en échec : 1b\. Local wrapper tool call'
        # Le WARN nomme l 'ENFANT — et c est celui que le faux serveur a spawn.
        $kidPid = @($second.FakeSeen | Where-Object { $_ -like 'kidpid:*' } | Select-Object -First 1)
        $kidPid | Should -Not -BeNullOrEmpty -Because "le faux serveur n a pas temoigne de son enfant : $($second.FakeSeen -join ' ; ')"
        $note | Should -Match ("child process pid=" + ($kidPid[0] -replace '^kidpid:', ''))
        $note | Should -Match '2 consecutive failure'
    }

    It "Quand la couche 1 echoue, la 1b est N/A : une seule ligne rouge pour une seule cause" -Skip:(-not $nodeAtDiscovery -or $env:OS -ne 'Windows_NT' -or $hostOfBusAtDiscovery) {
        $c = Invoke-HealthcheckTick -Mode 'answer' -ToolCallTimeoutSec 30 -Name 'no-wrapper' -WithoutWrapper
        $c.State.status | Should -Be 'RED' -Because $c.Output
        @($c.State.layers | Where-Object { $_.layer -eq '1. Local wrapper' })[0].status | Should -Be 'FAIL'
        $row = @($c.State.layers | Where-Object { $_.layer -eq '1b. Local wrapper tool call' })[0]
        $row.status | Should -Be 'N/A'
        $row.detail | Should -Match '^not tested: layer 1 did not pass \(FAIL: wrapper file missing\)$'
    }

    It "La 1b cesse d echouer pendant qu une autre couche reste rouge : la note DIT que la serie est remise a zero (#5141, revue Hermes P3)" -Skip:(-not $nodeAtDiscovery -or $env:OS -ne 'Windows_NT' -or $hostOfBusAtDiscovery) {
        # Etat amorce : tick precedent RED, DEUX echecs consecutifs de la sonde
        # profonde. Ce passage : la couche 1 tombe (wrapper absent) donc la 1b est
        # N/A et le tick reste RED — la note ne doit plus laisser croire que la
        # sonde profonde est toujours en echec.
        $state = Join-Path $TestDrive 'tick repo with space\outputs\mcp-watchdog\recover-state.json'
        [System.IO.File]::WriteAllText($state, (@{
            timestamp = ''; status = 'RED'; hostOfBus = $false; layers = @()
            firstRunDone = $true; naReported = $false; lastNoteTs = 0; lastNoteId = ''
            prevStatus = 'RED'; layer1bStreak = 2
        } | ConvertTo-Json -Depth 4), [System.Text.UTF8Encoding]::new($false))

        $c = Invoke-HealthcheckTick -Mode 'answer' -ToolCallTimeoutSec 30 -Name 'recover' -WithoutWrapper -StateFile $state
        $c.ExitCode | Should -Be 1 -Because $c.Output
        $c.State.status | Should -Be 'RED'
        $c.State.layer1bStreak | Should -Be 0 -Because "la serie est remise a zero : $($c.State | ConvertTo-Json -Compress)"
        $note = $c.Seen.read
        $note | Should -Not -BeNullOrEmpty -Because "aucune note recue : $($c.Output)"
        $note | Should -Match 'toujours RED'
        $note | Should -Match 'Sonde profonde : plus en echec sur ce passage'
        $note | Should -Match 'etait 2'
        $note | Should -Not -Match '2 echecs consecutifs'
    }
}

Describe "Healthcheck - publication reelle sous Windows PowerShell 5.1 (moteur de la tache planifiee)" {
    # Revue 6232550932 (PR #5209), points 2 et 3. Ces Its EXECUTENT la vraie Publish-HealthNote
    # — trois fonctions extraites verbatim du script, rien de recopie — dans un fils
    # powershell.exe 5.1, sur un depot factice dont le chemin contient un espace et un helper
    # factice qui ecrit ce qu'il a recu. Aucune note ne part : le helper factice ne connait
    # aucun store. -Skip hors Windows : le job unit-pester (ubuntu, pwsh 7) n'a pas
    # powershell.exe et le defaut ne s'y reproduit pas ; ces Its courent dans le job
    # marshall-scripts-pester (windows-latest), comme les suites #4503 et #4754.
    BeforeAll {
        $script:fxRoot = Join-Path $TestDrive 'repo with space'
        $script:fxServerDir = Join-Path $script:fxRoot 'mcps\internal\servers\roo-state-manager'
        New-Item -ItemType Directory -Path (Join-Path $script:fxServerDir 'scripts') -Force | Out-Null
        $helperJs = @'
import fs from 'node:fs';
// Writes down what reached the helper: its argv (are the two paths whole?) and the payload.
const i = process.argv.indexOf('--content-file');
let read = 'absent';
if (i > 0) { try { read = fs.readFileSync(process.argv[i + 1], 'utf8'); } catch (e) { read = 'ERR ' + e.code; } }
fs.writeFileSync(process.env.PROBE_WITNESS, JSON.stringify({ argv: process.argv.slice(2), read }));
fs.writeSync(1, JSON.stringify({ ok: true, base: 'fixture', pgSynced: true, unserialized: false }) + '\n');
process.exit(Number(process.env.PROBE_HELPER_EXIT || '0'));
'@
        [System.IO.File]::WriteAllText((Join-Path $script:fxServerDir 'scripts\rsm-dashboard-append.mjs'), $helperJs, [System.Text.UTF8Encoding]::new($false))

        $functions = foreach ($name in 'Get-HealthNoteId', 'Write-NoteStderr', 'Publish-HealthNote') {
            $m = [regex]::Match($script:hc, "(?ms)^function $name \{.*?^\}")
            if (-not $m.Success) { throw "function $name introuvable dans le script sous test" }
            $m.Value
        }
        # BOM : le fils est un 5.1, qui lit sans BOM en ANSI — et le script porte des em-dash.
        $script:fxFunctions = Join-Path $TestDrive 'publisher-functions.ps1'
        [System.IO.File]::WriteAllText($script:fxFunctions, ($functions -join "`r`n"), [System.Text.UTF8Encoding]::new($true))
        $script:fxChild = Join-Path $TestDrive 'publisher-child.ps1'
        $child = @'
param([string]$FunctionsFile, [string]$RepoRoot, [string]$RsmServerDir, [string]$Witness, [int]$HelperExit)
# Same preference as the real script: the functions must meet the same error semantics.
$ErrorActionPreference = 'Continue'
. $FunctionsFile
$env:PROBE_WITNESS = $Witness
$env:PROBE_HELPER_EXIT = [string]$HelperExit
$r = Publish-HealthNote -Level 'INFO' -Text 'probe payload' -NoteId 'probe-note'
[pscustomobject]@{ engine = $PSVersionTable.PSVersion.ToString(); Ok = $r.Ok; Verdict = $r.Verdict } | ConvertTo-Json -Compress
'@
        [System.IO.File]::WriteAllText($script:fxChild, $child, [System.Text.UTF8Encoding]::new($false))

        function script:Invoke-PublisherUnder51 {
            param([string]$Name, [int]$HelperExit)
            $witness = Join-Path $TestDrive "witness-$Name.json"
            $raw = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script:fxChild `
                -FunctionsFile $script:fxFunctions -RepoRoot $script:fxRoot -RsmServerDir $script:fxServerDir `
                -Witness $witness -HelperExit $HelperExit 2>&1 | Out-String
            $text = $raw.Trim()
            $r = $null
            try { $r = $text | ConvertFrom-Json } catch { $r = $null }
            if ($null -eq $r) { throw "le fils powershell.exe n'a pas rendu de verdict (HelperExit=$HelperExit) : $text" }
            $seen = $null
            if (Test-Path -LiteralPath $witness) { $seen = Get-Content -LiteralPath $witness -Raw | ConvertFrom-Json }
            [pscustomobject]@{ Engine = $r.engine; Ok = $r.Ok; Verdict = $r.Verdict; Seen = $seen }
        }
    }

    It "Une publication reussie est jugee publiee : exit=0, Ok vrai — et le helper a recu les deux chemins entiers" -Skip:($env:OS -ne 'Windows_NT') {
        $r = Invoke-PublisherUnder51 -Name 'ok' -HelperExit 0
        $r.Engine | Should -Match '^5\.1' -Because "ce It ne prouve quelque chose que sous le moteur de la tache (moteur du fils : $($r.Engine))"
        $r.Ok | Should -BeTrue -Because "verdict rendu : $($r.Verdict)"
        $r.Verdict | Should -Match 'exit=0\b' -Because 'sans lecture de la poignee, 5.1 rend un code vide et la note passe pour non publiee'
        $r.Seen | Should -Not -BeNullOrEmpty -Because 'le helper factice n a rien ecrit : il n a pas ete lance avec un chemin entier'
        $r.Seen.read | Should -Be '[INFO] probe payload' -Because 'la charge est "[<Level>] <texte>" (gap 1)'
        # Le chemin du helper est prouve entier par le fait meme que le helper a tourne (un
        # chemin coupe = MODULE_NOT_FOUND, pas de temoin) ; process.argv[2..] d un module ESM
        # commence apres le script.
        @($r.Seen.argv) | Should -Be @('--machine', $env:COMPUTERNAME, '--content-file', (Join-Path $script:fxRoot 'outputs\mcp-watchdog\note-probe-note.txt')) -Because 'la charge doit arriver au helper en un seul argument, espace comprise'
    }

    It "Un helper qui sort en 7 est juge non publie : exit=7 — le code de sortie est lu, pas suppose" -Skip:($env:OS -ne 'Windows_NT') {
        $r = Invoke-PublisherUnder51 -Name 'ko' -HelperExit 7
        $r.Engine | Should -Match '^5\.1' -Because "moteur du fils : $($r.Engine)"
        $r.Ok | Should -BeFalse -Because 'un helper en echec n est jamais une publication reussie'
        $r.Verdict | Should -Match 'exit=7\b' -Because 'le verdict doit porter le code de sortie du helper'
    }
}

Describe "Install schtask - contrat du deploiement" {
    It "Doit brancher mcp-chain-healthcheck.ps1 avec -Scheduled" {
        $script:inst | Should -Match 'mcp-chain-healthcheck\.ps1'
        $script:inst | Should -Match '-Scheduled"'
    }

    It "Trigger par defaut : toutes les 5 minutes" {
        $script:inst | Should -Match '\[int\]\$IntervalMinutes\s*=\s*5'
    }

    It "Principal utilisateur courant (GDriveFS + .env), pas SYSTEM" {
        $script:inst | Should -Match '-UserId \$env:USERNAME'
        $script:inst | Should -Match '-LogonType Interactive'
        $script:inst | Should -Not -Match "'NT AUTHORITY\\SYSTEM'|'SYSTEM'\s*`$|#\s*UserId\s*=\s*'SYSTEM'"
    }

    It "ScriptPath resolu relativement (aucun chemin de lecteur hardcode)" {
        $script:inst | Should -Match 'Join-Path \$PSScriptRoot ''mcp-chain-healthcheck\.ps1'''
        $script:inst | Should -Not -Match "'D:\\roo-extensions|'C:\\dev"
    }

    It "L'install ne doit contenir aucune sequence de reparation de composants (docker, MCP-Proxy-RSM)" {
        $script:inst | Should -Not -Match 'docker'
        $script:inst | Should -Not -Match 'MCP-Proxy-RSM'
    }
}
