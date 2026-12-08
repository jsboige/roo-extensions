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
