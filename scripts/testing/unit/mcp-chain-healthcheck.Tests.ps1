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
# Exception : le dernier Describe EXECUTE la publication dans un fils powershell.exe 5.1
# (node requis ; saute hors Windows ; en CI par marshall-scripts-pester, windows-latest).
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

    It "Doit definir un intervalle de battement (HeartbeatMinutes, defaut 60)" {
        $script:hc | Should -Match '\[int\]\$HeartbeatMinutes\s*=\s*60'
    }

    It "Doit publier un battement GREEN periodique (branche heartbeat)" {
        $script:hc | Should -Match "publishReason = 'heartbeat'"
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
