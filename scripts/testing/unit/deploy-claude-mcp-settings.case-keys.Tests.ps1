# Tests unitaires pour scripts/deployment/deploy-claude-mcp-settings.ps1
# Lecture de ~/.claude.json quand deux cles ne different que par la casse (#4149).
#
# Bug d'origine : le script faisait `$ClaudeJsonRaw | ConvertFrom-Json`, qui
# construit un PSObject. Une table de membres PSObject est INSENSIBLE a la
# casse et ne peut pas porter deux noms differant seulement par la casse : les
# DEUX moteurs REJETTENT un tel document (5.1 : "DuplicateKeysInJsonString" en
# nommant les deux cles ; 7 : renvoie vers -AsHashtable). Or ~/.claude.json en
# contient un en permanence — les cles de `projects` sont des chemins, et Claude
# Code enregistre le meme dossier avec G:/ et g:/ selon la casse du lecteur de
# disque rapportee par VS Code (mesure myia-ai-01, 30/11 : une paire
# G:/Mon Drive/... | g:/Mon Drive/...). Le deploy mourait donc au parsing, avant
# d'ecrire quoi que ce soit : la livraison F1 n'a jamais ete appliquee.
#
# Preuve demandee : un seat factice porte DEUX entrees `projects` de casse
# differente avec des contenus DISTINCTS, plus des mcpServers existants
# (dont deux non geres). Le VRAI script est execute (ecriture reelle, pas
# -WhatIf) et le fichier relu doit porter les deux entrees intactes, les
# serveurs geres mis a jour et les non-geres preserves.
#
# Le parseur de la SECTION TEST est ecrit ici, en local : l'instrument de
# verification ne doit pas etre l'instrument verifie (un helper casse ne peut
# pas valider sa propre sortie).
#
# Syntaxe Pester v5 — portable pwsh Windows et Linux. Aucun reseau : les
# fixtures portent la version matchante pour que Resolve-McpRuntimeEntry
# court-circuite npm install.
#
# Usage:
#   powershell -NoProfile -Command "Invoke-Pester -Path ./scripts/testing/unit/deploy-claude-mcp-settings.case-keys.Tests.ps1 -Output Detailed"
#   pwsh       -NoProfile -Command "Invoke-Pester -Path ./scripts/testing/unit/deploy-claude-mcp-settings.case-keys.Tests.ps1 -Output Detailed"

BeforeAll {
    $script:repoRoot = (Resolve-Path -Path "$PSScriptRoot/../../..").Path
    $script:deployScript = Join-Path $repoRoot "scripts/deployment/deploy-claude-mcp-settings.ps1"
    $script:libPath = Join-Path $repoRoot "scripts/deployment/mcp-runtime.lib.ps1"
    $script:source = [System.IO.File]::ReadAllText($deployScript)

    $script:tmpRoot = Join-Path ([System.IO.Path]::GetTempPath()) "casekeys-4149-$([Guid]::NewGuid().ToString('N').Substring(0,8))"
    New-Item -ItemType Directory -Path $tmpRoot -Force | Out-Null

    # Parseur LOCAL du test — meme couple d'API que le produit, mais ecrit ici
    # pour que les assertions ne dependent pas du helper sous test. Il porte le
    # nom de helper portable que reconnait pwsh-engine-portability.Tests.ps1 ;
    # le Describe de la lib le masque en dot-sourcant la lib (portee enfant) et
    # verifie la provenance de la fonction resolue avant de la tester.
    function ConvertFrom-JsonToDictionary {
        param([Parameter(Mandatory = $true)][string]$Json)
        if ($PSVersionTable.PSVersion.Major -ge 6) {
            return ($Json | ConvertFrom-Json -AsHashtable)
        }
        Add-Type -AssemblyName System.Web.Extensions -ErrorAction Stop
        $serializer = New-Object System.Web.Script.Serialization.JavaScriptSerializer
        $serializer.MaxJsonLength = [int]::MaxValue
        $serializer.RecursionLimit = 1000
        return $serializer.DeserializeObject($Json)
    }

    function ConvertFrom-TestJsonText {
        param([string]$Path)
        return ConvertFrom-JsonToDictionary -Json ([System.IO.File]::ReadAllText($Path, [System.Text.UTF8Encoding]::new($false)))
    }

    function New-CaseVariantSeat {
        # .claude.json ecrit comme TEXTE : une table de hachage PowerShell est
        # insensible a la casse et collapserait justement les deux entrees que
        # ce fixture doit porter.
        param([string]$Root)
        $seatHomePath = Join-Path $Root "seat-$([Guid]::NewGuid().ToString('N').Substring(0,6))"
        New-Item -ItemType Directory -Path (Join-Path $seatHomePath '.claude') -Force | Out-Null
        $lines = @(
            '{'
            '  "numStartups": 7,'
            '  "theme": "dark",'
            '  "projects": {'
            '    "G:/Mon Drive/Workspace": {'
            '      "allowedTools": ["Read"],'
            '      "history": [{ "display": "upper-case entry" }]'
            '    },'
            '    "g:/Mon Drive/Workspace": {'
            '      "allowedTools": ["Bash"],'
            '      "history": [{ "display": "lower-case entry" }]'
            '    },'
            '    "D:/plain": { "allowedTools": [] }'
            '  },'
            '  "mcpServers": {'
            '    "roo-state-manager": {'
            '      "command": "node",'
            '      "args": ["C:/stale/mcp-wrapper.cjs"],'
            '      "cwd": "C:/stale/",'
            '      "env": { "ROO_FLEET_ROSTER": "seat-a,seat-b", "QDRANT_URL": "http://seat-only" },'
            '      "alwaysAllow": ["conversation_browser"]'
            '    },'
            '    "sk-agent": { "command": "node", "args": ["sk.js"] },'
            '    "jupyter-papermill": { "command": "python", "args": ["-m", "papermill_mcp.main"], "env": { "PAPERMILL_HOME": "D:/pm" } },'
            '    "searxng": {'
            '      "command": "npx",'
            '      "args": ["-y", "mcp-searxng"],'
            '      "env": { "SEARXNG_URL": "https://seat.local/" },'
            '      "alwaysAllow": ["searxng_web_search"]'
            '    }'
            '  },'
            '  "env": { "TOP_LEVEL_KEPT": "yes" }'
            '}'
        )
        [System.IO.File]::WriteAllText((Join-Path $seatHomePath '.claude.json'), ($lines -join "`n"))
        [System.IO.File]::WriteAllText((Join-Path $seatHomePath '.claude/settings.json'), (@{ env = @{} } | ConvertTo-Json -Depth 5))
        return $seatHomePath
    }

    function Install-RuntimesForSeat {
        # Les runtimes sont installes sous <USERPROFILE>/.claude/mcp-runtimes par
        # le script ; on pre-remplit CE chemin (le Root est derive de
        # USERPROFILE, pas parametrable). Retourne les chemins de bin attendus,
        # construits ici pour eviter toute arithmetique de separateurs.
        param([string]$SeatHome)
        $runtimes = Join-Path (Join-Path $SeatHome '.claude') 'mcp-runtimes'
        $bins = @{}
        foreach ($spec in @(
            @{ Name = 'playwright'; Package = '@playwright/mcp'; Version = '0.0.83'; Bin = 'cli.js' },
            @{ Name = 'searxng';    Package = 'mcp-searxng';    Version = '2.9.0';  Bin = 'dist/cli.js' }
        )) {
            $dir = Join-Path $runtimes $spec.Name
            $pkgDir = Join-Path $dir (Join-Path 'node_modules' $spec.Package)
            New-Item -ItemType Directory -Path $pkgDir -Force | Out-Null
            $manifest = @{ name = $spec.Package; version = $spec.Version; bin = $spec.Bin } | ConvertTo-Json -Depth 5
            [System.IO.File]::WriteAllText((Join-Path $pkgDir 'package.json'), $manifest)
            $binPath = Join-Path $pkgDir $spec.Bin
            New-Item -ItemType Directory -Path (Split-Path $binPath -Parent) -Force | Out-Null
            New-Item -ItemType File -Path $binPath -Force | Out-Null
            $bins[$spec.Name] = $binPath
        }
        return $bins
    }

    function Invoke-DeployOnSeat {
        param([string]$SeatHome)
        $oldHome = $env:USERPROFILE
        $oldComputer = $env:COMPUTERNAME
        try {
            $env:USERPROFILE = $SeatHome
            $env:COMPUTERNAME = if ($oldComputer) { $oldComputer } else { 'pester-seat' }
            & $deployScript 2>&1 | Out-Null
        } finally {
            $env:USERPROFILE = $oldHome
            $env:COMPUTERNAME = $oldComputer
        }
    }
}

AfterAll {
    if (Test-Path $tmpRoot) { Remove-Item -Recurse -Force $tmpRoot -ErrorAction SilentlyContinue }
}

Describe 'mcp-runtime.lib: parseur JSON sensible a la casse (#4149)' {
    BeforeAll {
        . (Join-Path $repoRoot "scripts/deployment/mcp-runtime.lib.ps1")
    }

    It 'la fonction testee est celle de la lib, pas le parseur local du test' {
        # Meme nom des deux cotes : sans ce controle, une lib qui ne definirait
        # plus le helper laisserait les tests suivants passer sur l'oracle.
        $resolved = Get-Command ConvertFrom-JsonToDictionary -CommandType Function
        (Split-Path -Leaf $resolved.ScriptBlock.File) | Should -Be 'mcp-runtime.lib.ps1'
    }

    It 'ConvertFrom-JsonToDictionary accepte deux cles qui ne different que par la casse' {
        # Le seul fait que le document PARSE est deja la moitie du correctif ;
        # l'autre moitie est que les deux valeurs restent distinctes.
        $doc = ConvertFrom-JsonToDictionary -Json '{"a":1,"A":2,"nested":{"b":3}}'
        ($doc -is [System.Collections.IDictionary]) | Should -BeTrue
        $doc['a'] | Should -Be 1
        $doc['A'] | Should -Be 2
        $doc['nested']['b'] | Should -Be 3
        $doc.Count | Should -Be 3
    }

    It 'Get-JsonMapEntries rend les CLES JSON, jamais les membres .NET du dictionnaire' {
        # Sans ce helper, une boucle sur .PSObject.Properties d'un dictionnaire
        # rendrait Comparer/Count/Keys/... et le takeover searxng copierait ces
        # membres dans ~/.claude.json — panne silencieuse, pas d'exception.
        $doc = ConvertFrom-JsonToDictionary -Json '{"a":1,"A":2}'
        $names = @(Get-JsonMapEntries -Map $doc | ForEach-Object { $_.Name })
        $names.Count | Should -Be 2
        $names | Should -Contain 'a'
        $names | Should -Contain 'A'
        $names | Should -Not -Contain 'Comparer'
        $names | Should -Not -Contain 'Keys'

        # Et la forme PSObject historique reste servie (fixtures construites a
        # la main, contrats des tests existants).
        $pso = [pscustomobject]@{ x = 1; y = 2 }
        $psoNames = @(Get-JsonMapEntries -Map $pso | ForEach-Object { $_.Name })
        ($psoNames -join ',') | Should -Be 'x,y'
    }
}

Describe 'deploy-claude-mcp-settings: project keys casse-variantes (#4149)' {
    It 'le script lit ~/.claude.json avec le parseur sensible a la casse' {
        $source | Should -Match 'ConvertFrom-JsonToDictionary -Json \$ClaudeJsonRaw'
        # Garde de non-regression : la lecture de .claude.json ne doit plus
        # passer par le pipeline PSObject. (settings.json a sa propre lecture,
        # decision documentee dans le script : cles non derivees de chemins.)
        $source | Should -Not -Match '\$ClaudeJsonRaw\s*\|\s*ConvertFrom-Json'
    }

    # Les tests executoires tournent le VRAI script : cible Windows par
    # conception (chemins backslash literals + $env:USERPROFILE). La jambe Linux
    # du job unit-pester ne garde que les invariants textuels ci-dessus.
    $onWindows = ($env:OS -eq 'Windows_NT')   # robuste PS 5.1 ET pwsh 7

    It 'EXECUTION sur seat a cles projects casse-variantes : les deux entrees survivent intactes' -Skip:(-not $onWindows) {
        $seat = New-CaseVariantSeat -Root $tmpRoot
        $bins = Install-RuntimesForSeat -SeatHome $seat

        Invoke-DeployOnSeat -SeatHome $seat

        $claudeJsonPath = Join-Path $seat '.claude.json'
        Test-Path $claudeJsonPath | Should -BeTrue

        # Preuve de succes de l'ecriture : le backup n'est cree qu'apres le
        # parsing et la serialisation reussis, juste avant l'ecriture.
        @(Get-ChildItem -Path $seat -Filter '.claude.json.backup-*').Count | Should -Be 1

        # Assertions sur le TEXTE, insensibles a tout parseur : les deux cles
        # casse-variantes et leurs contenus distincts sont dans le fichier.
        # ([regex]::IsMatch a DEUX arguments : sensible a la casse par defaut ;
        #  le 3e argument serait un RegexOptions, pas un StringComparison.)
        $raw = [System.IO.File]::ReadAllText($claudeJsonPath)
        [regex]::IsMatch($raw, '"G:/Mon Drive/Workspace"\s*:') | Should -BeTrue
        [regex]::IsMatch($raw, '"g:/Mon Drive/Workspace"\s*:') | Should -BeTrue
        $raw | Should -Match 'upper-case entry'
        $raw | Should -Match 'lower-case entry'

        # Assertions structurelles : chaque entree a GARDE son contenu, aucune
        # fusion ni echange entre les deux.
        $written = ConvertFrom-TestJsonText -Path $claudeJsonPath
        $projects = $written['projects']
        $projects.Count | Should -Be 3
        (@($projects['G:/Mon Drive/Workspace']['allowedTools']) -join ',') | Should -Be 'Read'
        (@($projects['g:/Mon Drive/Workspace']['allowedTools']) -join ',') | Should -Be 'Bash'
        $projects['G:/Mon Drive/Workspace']['history'][0]['display'] | Should -Be 'upper-case entry'
        $projects['g:/Mon Drive/Workspace']['history'][0]['display'] | Should -Be 'lower-case entry'
        @($projects['D:/plain']['allowedTools']).Count | Should -Be 0

        # Les AUTRES cles de premier niveau gardent leur valeur.
        $written['numStartups'] | Should -Be 7
        $written['theme'] | Should -Be 'dark'
        $written['env']['TOP_LEVEL_KEPT'] | Should -Be 'yes'

        # mcpServers : trois gerees (dont searxng repris) + deux non gerees.
        $servers = $written['mcpServers']
        @($servers.Keys).Count | Should -Be 5
        @($servers.Keys) | Should -Contain 'roo-state-manager'
        @($servers.Keys) | Should -Contain 'playwright'
        @($servers.Keys) | Should -Contain 'searxng'
        @($servers.Keys) | Should -Contain 'sk-agent'
        @($servers.Keys) | Should -Contain 'jupyter-papermill'
        (@($servers['sk-agent']['args']) -join ',') | Should -Be 'sk.js'
        $servers['jupyter-papermill']['env']['PAPERMILL_HOME'] | Should -Be 'D:/pm'

        # searxng : launcher remplace, champs par siege du takeover preserves.
        $servers['searxng']['command'] | Should -Be 'node'
        $servers['searxng']['args'][0] | Should -Be $bins['searxng']
        $servers['searxng']['env']['SEARXNG_URL'] | Should -Be 'https://seat.local/'
        (@($servers['searxng']['alwaysAllow']) -join ',') | Should -Be 'searxng_web_search'

        # roo-state-manager : meme regle — le triplet launcher est remplace,
        # l'env et l'alwaysAllow du siege survivent (#4149, 8 cles sur ai-01).
        $rsm = $servers['roo-state-manager']
        $rsm['command'] | Should -Be 'node'
        $rsm['args'][0] | Should -Not -Be 'C:/stale/mcp-wrapper.cjs'
        $rsm['args'][0] | Should -Match 'mcp-wrapper\.cjs$'
        $rsm['cwd'] | Should -Not -Be 'C:/stale/'
        $rsm['env']['ROO_FLEET_ROSTER'] | Should -Be 'seat-a,seat-b'
        $rsm['env']['QDRANT_URL'] | Should -Be 'http://seat-only'
        (@($rsm['alwaysAllow']) -join ',') | Should -Be 'conversation_browser'

        # settings.json : les quatre corrections env de la meme execution.
        $settings = Get-Content (Join-Path $seat '.claude/settings.json') -Raw | ConvertFrom-Json
        [string]$settings.env.CLAUDE_AUTOCOMPACT_PCT_OVERRIDE | Should -Be '90'
        [string]$settings.env.CLAUDE_CODE_AUTO_COMPACT_WINDOW | Should -Be '200000'
        [string]$settings.env.MCP_TOOL_TIMEOUT | Should -Be '900000'
        [string]$settings.env.MCP_TIMEOUT | Should -Be '300000'
    }
}
