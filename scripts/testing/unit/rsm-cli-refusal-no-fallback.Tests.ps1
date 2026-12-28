<#
.SYNOPSIS
    #5139 (volet listener-refusal) : un REFUS de la CLI (clé machine non
    canonique) n'est PAS contourné par le repli fichier.

.DESCRIPTION
    rsm-dashboard-append.mjs refuse une clé `machine` non canonique
    (alias 'ai-01', machine inconnue) : elle écrit son message sur STDERR et
    sort en 2 (scripts/rsm-dashboard-append.mjs, garde #5139). Les trois
    scripts qui postent sur un tableau MACHINE lisaient ce exit comme
    "échec" et repliaient sur l'écriture fichier directe — un SECOND
    écrivain qui recréait exactement la clé refusée (machine-ai-01.md).
    Le refus était donc contourné, et l'alias malgré tout écrit sur disque.

    Contrat testé (demande d'ai-01, 25/12) :
      - sortie non nulle ET marqueur de REFUS sur stderr  -> AUCUN fichier
        écrit, le message du refus reste dans le journal ;
      - toute AUTRE sortie non nulle (panne PG, exit 1, usage exit 2 sans
        marqueur) -> le repli fichier d'aujourd'hui est conservé (une
        escalade ne doit jamais être perdue sur une panne) ;
      - sortie 0 : le JSON est parsé même si stderr porte un WARN.

    Suites de la revue rx#5817 (#5139, volet listener-suites) :
      - un contenu REFUSÉ par la CLI (exit 2, "ERREUR: contenu refusé : ...")
        est un refus lui aussi — le repli écrirait le contenu refusé ;
      - la décoration 5.1 anglaise ("At line:...") est coupée comme la
        française ("Au caractère ...") ;
      - un siège dont l'identité ($HeartbeatMachineId) est un alias court
        refuse de démarrer (exit 78 ; le wrapper arrête sa chaîne) ;
      - l'appelant du classifieur (Write-MachineDashboardAlert) est joué
        POUR DE VRAI avec la sentinelle, pas seulement vérifié par ordre
        dans le texte.

    Harness : extraction AST des fonctions (les scripts ont un mutex et une
    boucle principale : ils ne sont pas dot-sourçables) + faux CLI node
    exécuté pour de vrai (node + chemin + args + code de sortie), exactement
    comme dashboard-listener-pg-path.Tests.ps1. Le cache
    $script:RsmScriptsDirCache est la couture (Get-RsmScriptsDir la lit
    en tête).

    Excluded from CI? No — unit suite, effets limités à un dossier temp.
#>

Describe 'RSM CLI refusal is not bypassed by the file fallback (#5139)' {
    BeforeAll {
        $repoRoot = (Resolve-Path "$PSScriptRoot\..\..\..").Path
        $script:ListenerPath = Join-Path $repoRoot 'scripts/dashboard-scheduler/dashboard-listener.ps1'
        $script:FleetPath = Join-Path $repoRoot 'scripts/dashboard-scheduler/check-all-listeners.ps1'
        $script:ClassifierPath = Join-Path $repoRoot 'scripts/diagnostic/classify-machine-usability.ps1'

        # REND le TEXTE des fonctions, jamais la fonction elle-meme : un
        # Invoke-Expression dans un helper definirait la fonction dans la
        # portee de ce helper, perdue des son retour (mesure : 7 echecs
        # CommandNotFoundException au premier jet de ce fichier).
        function Get-FunctionTexts([string]$path, [string[]]$names) {
            $parseErrors = $null
            $tokens = $null
            $ast = [System.Management.Automation.Language.Parser]::ParseFile(
                $path, [ref]$tokens, [ref]$parseErrors)
            if (@($parseErrors).Count -gt 0) {
                throw "parse errors in $path : $(@($parseErrors)[0].Message)"
            }
            $defs = $ast.FindAll(
                { param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] },
                $true)
            $texts = @()
            foreach ($name in $names) {
                $d = $defs | Where-Object Name -EQ $name | Select-Object -First 1
                if (-not $d) { throw "$name not found in $path" }
                $texts += $d.Extent.Text
            }
            return $texts
        }

        # Faux RSM root : les stubs node sont réellement exécutés.
        $script:TmpRsm = Join-Path ([System.IO.Path]::GetTempPath()) ("c5139rsm-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
        New-Item -ItemType Directory -Path (Join-Path $script:TmpRsm 'scripts') -Force | Out-Null

        # Racine partagée : cible des replis fichier.
        $script:TmpShared = Join-Path ([System.IO.Path]::GetTempPath()) ("c5139sh-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
        New-Item -ItemType Directory -Path (Join-Path $script:TmpShared 'dashboards') -Force | Out-Null

        function Set-FakeCli([string]$Name, [string]$JsCode) {
            [System.IO.File]::WriteAllText((Join-Path $script:TmpRsm "scripts/$Name"), $JsCode, [System.Text.UTF8Encoding]::new($false))
        }

        # Le message EXACT de la CLI (dashboard.ts: machineKeyRefusalMessage) :
        # accent compris — la détection se fait sur le marqueur ASCII
        # "REFUS... (#5139)", donc l'encodage de la console n'y change rien.
        $script:RefusalJs = 'process.stderr.write("' + [char]0x26D4 + ' REFUS' + [char]0x00C9 + ' (#5139): machine ''ai-01'' est un alias de ''myia-ai-01'' - l''ecriture aurait cree la cle ''machine-ai-01''.\n"); process.exit(2);'
        $script:UsageJs = 'process.stderr.write("usage: rsm-dashboard-append.mjs --machine <id> --content <text>\n"); process.exit(2);'
        $script:FailJs = 'process.stderr.write("ERREUR: ecriture GDrive impossible\n"); process.exit(1);'
        $script:OkWarnJs = 'process.stderr.write("WARN: chemin PG lent pris\n"); process.stdout.write(JSON.stringify({ok:true,key:"machine-ai-01",messageId:"ai-01:listener:ic-fake",pgSynced:true}));'
        # #5139 suites : la CLI refuse aussi un CONTENU (garde de tag #3761,
        # usageError de rsm-dashboard-append.mjs) : "ERREUR: contenu refusé : ..."
        # sur stderr puis la ligne Usage, exit 2.
        $script:ContentRefusalJs = 'process.stderr.write("ERREUR: contenu refus' + [char]0x00E9 + ' : tag [ERROR] interdit sur la surface machine\n"); process.stderr.write("Usage: node scripts/rsm-dashboard-append.mjs --machine <id> (--content-file <f> | --content <text>)\n"); process.exit(2);'
        # Même refus, précédé de la décoration PowerShell 5.1 ANGLAISE (Windows
        # anglais : "At line:... char:...", "+ CategoryInfo ...").
        $script:RefusalEnglishDecorJs = 'process.stderr.write(String.fromCharCode(0x26D4) + " REFUS' + [char]0x00C9 + ' (#5139): machine ''ai-01'' est un alias de ''myia-ai-01'' -- l''ecriture aurait cree la cle ''machine-ai-01''.\nAt line:1 char:1\n+ node scripts/rsm-dashboard-append.mjs --machine ai-01\n+ CategoryInfo          : NotSpecified\n"); process.exit(2);'

        # Harnais execute par powershell.exe 5.1 : les fonctions du listener y
        # sont extraites du VRAI fichier, le journal tombe dans un fichier (les
        # fichiers sont les seuls temoins qui traversent la frontiere du process).
        $script:HarnessPs1 = @'
param([string]$Script, [string]$ScriptsDir, [string]$LogFile, [string]$Dash, [string]$MachineId, [string]$Content)
$ErrorActionPreference = 'Continue'
$script:RsmScriptsDirCache = $ScriptsDir
$parseErrors = $null
$tokens = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Script, [ref]$tokens, [ref]$parseErrors)
$defs = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true)
foreach ($name in @('Invoke-RsmCliJson', 'Get-RsmScriptsDir', 'Write-MachineDashboardMessage')) {
    $d = $defs | Where-Object Name -EQ $name | Select-Object -First 1
    if (-not $d) { throw "$name not found in $Script" }
    Invoke-Expression $d.Extent.Text
}
function Write-Log { param($level, $msg) [System.IO.File]::AppendAllText($LogFile, "[$level] $msg`r`n") }
$id = Write-MachineDashboardMessage $Dash $MachineId $Content
Write-Output ("ps=" + $PSVersionTable.PSVersion.Major)
Write-Output ("posted=[" + $id + "]")
'@
    }
    AfterAll {
        foreach ($d in @($script:TmpRsm, $script:TmpShared)) {
            if ($d -and (Test-Path $d)) { Remove-Item $d -Recurse -Force -ErrorAction SilentlyContinue }
        }
    }
    BeforeEach {
        $script:RsmScriptsDirCache = Join-Path $script:TmpRsm 'scripts'
        $script:LogLines = @()
        Get-ChildItem (Join-Path $script:TmpShared 'dashboards') -File -ErrorAction SilentlyContinue |
            Remove-Item -Force -ErrorAction SilentlyContinue
    }

    Context 'dashboard-listener.ps1 - Write-MachineDashboardMessage' {
        BeforeAll {
            # Invoke-Expression ici (pas dans un helper) : les fonctions
            # doivent naitre dans la portée du bloc, visible des It.
            foreach ($t in (Get-FunctionTexts $script:ListenerPath @('Invoke-RsmCliJson', 'Get-RsmScriptsDir', 'Write-MachineDashboardMessage'))) {
                Invoke-Expression $t
            }
            # Journal capturé : la fonction extraite appelle le Write-Log du scope.
            function Write-Log { param($level, $msg) $script:LogLines += "[$level] $msg" }
        }
        BeforeEach {
            $script:ListenerDash = Join-Path $script:TmpShared 'dashboards/machine-ai-01.md'
        }
        It 'a REFUSED machine key writes NO file and logs the refusal' {
            Set-FakeCli 'rsm-dashboard-append.mjs' $script:RefusalJs
            $id = Write-MachineDashboardMessage $script:ListenerDash 'ai-01' '[WARN][LISTENER][#3761] escalation refusee'
            Test-Path $script:ListenerDash | Should -BeFalse -Because 'the file fallback is a SECOND writer: it would recreate the very key the CLI refused (machine-ai-01.md)'
            $id | Should -BeNullOrEmpty -Because 'nothing was posted'
            ($script:LogLines -join "`n") | Should -Match 'REFUS' -Because 'the refusal message must stay in the log'
            ($script:LogLines -join "`n") | Should -Match '#5139' -Because 'the refusal must be identifiable'
        }
        It 'a non-zero exit WITHOUT the refusal marker keeps the file fallback (exit 1 = outage)' {
            Set-FakeCli 'rsm-dashboard-append.mjs' $script:FailJs
            $id = Write-MachineDashboardMessage $script:ListenerDash 'ai-01' '[WARN][LISTENER][#3761] escalation sur panne'
            Test-Path $script:ListenerDash | Should -BeTrue -Because 'an escalation must never be lost on an outage'
            $id | Should -BeLike 'ai-01:listener:ic-*'
        }
        It 'a usage error (exit 2, no marker) keeps the file fallback' {
            Set-FakeCli 'rsm-dashboard-append.mjs' $script:UsageJs
            $id = Write-MachineDashboardMessage $script:ListenerDash 'ai-01' '[WARN][LISTENER][#3761] escalation sur erreur usage'
            Test-Path $script:ListenerDash | Should -BeTrue -Because 'only a REFUS forbids the fallback - exit 2 alone is the CLI usage code'
            $id | Should -BeLike 'ai-01:listener:ic-*'
        }
        It 'exit 0 with a WARN on stderr still parses the JSON (no refusal, no fallback)' {
            Set-FakeCli 'rsm-dashboard-append.mjs' $script:OkWarnJs
            $id = Write-MachineDashboardMessage $script:ListenerDash 'ai-01' '[WARN][LISTENER][#3761] escalation normale'
            $id | Should -Be 'ai-01:listener:ic-fake'
            Test-Path $script:ListenerDash | Should -BeFalse
        }
        It 'a refused CONTENT (exit 2, contenu refuse) writes NO file and logs the refusal (#5139 suite)' {
            Set-FakeCli 'rsm-dashboard-append.mjs' $script:ContentRefusalJs
            $id = Write-MachineDashboardMessage $script:ListenerDash 'ai-01' '[ERROR] escalation que la CLI refuse'
            Test-Path $script:ListenerDash | Should -BeFalse -Because 'the file fallback would write the content the CLI just refused'
            $id | Should -BeNullOrEmpty -Because 'nothing was posted'
            ($script:LogLines -join "`n") | Should -Match 'contenu refus' -Because 'the content refusal must stay in the log'
        }
        It 'the English PS 5.1 decoration (At line:...) is cut from the logged refusal (#5139 suite)' {
            Set-FakeCli 'rsm-dashboard-append.mjs' $script:RefusalEnglishDecorJs
            $null = Write-MachineDashboardMessage $script:ListenerDash 'ai-01' '[WARN][LISTENER][#3761] escalation'
            $log = ($script:LogLines -join "`n")
            $log | Should -Match '#5139'
            $log | Should -Not -Match 'At line|CategoryInfo' -Because 'the English decoration is noise, it is cut like the French one'
            Test-Path $script:ListenerDash | Should -BeFalse
        }
    }

    Context 'check-all-listeners.ps1 - Add-MachineDashboardMessage' {
        BeforeAll {
            foreach ($t in (Get-FunctionTexts $script:FleetPath @('Invoke-RsmCliJson', 'Get-RsmScriptsDir', 'Add-MachineDashboardMessage'))) {
                Invoke-Expression $t
            }
        }
        BeforeEach {
            $script:primarySharedPath = $script:TmpShared
        }
        It 'a REFUSED machine key writes NO file and reports the refusal' {
            Set-FakeCli 'rsm-dashboard-append.mjs' $script:RefusalJs
            $post = Add-MachineDashboardMessage 'ai-01' '[FLEET-ALERT] refus'
            $post.posted | Should -BeFalse
            $post.via | Should -Be 'none'
            $post.refused | Should -BeTrue
            Test-Path (Join-Path $script:TmpShared 'dashboards/machine-ai-01.md') | Should -BeFalse -Because 'the fallback would recreate the refused key'
        }
        It 'a non-zero exit WITHOUT the refusal marker keeps the file fallback' {
            Set-FakeCli 'rsm-dashboard-append.mjs' $script:FailJs
            $post = Add-MachineDashboardMessage 'ai-01' '[FLEET-ALERT] panne'
            $post.posted | Should -BeTrue
            $post.via | Should -Be 'file'
            Test-Path (Join-Path $script:TmpShared 'dashboards/machine-ai-01.md') | Should -BeTrue
        }
        It 'a refused CONTENT writes NO file and reports the refusal (#5139 suite)' {
            Set-FakeCli 'rsm-dashboard-append.mjs' $script:ContentRefusalJs
            $post = Add-MachineDashboardMessage 'ai-01' '[ERROR] contenu que la CLI refuse'
            $post.posted | Should -BeFalse
            $post.via | Should -Be 'none'
            $post.refused | Should -BeTrue
            Test-Path (Join-Path $script:TmpShared 'dashboards/machine-ai-01.md') | Should -BeFalse -Because 'the fallback would write the refused content'
        }
    }

    Context 'classify-machine-usability.ps1 - Invoke-RsmCliJson' {
        BeforeAll {
            foreach ($t in (Get-FunctionTexts $script:ClassifierPath @('Invoke-RsmCliJson', 'Get-RsmScriptsDir'))) {
                Invoke-Expression $t
            }
        }
        It 'reports a refusal as a sentinel (refused, message kept) instead of $null' {
            Set-FakeCli 'rsm-dashboard-append.mjs' $script:RefusalJs
            $cli = Invoke-RsmCliJson 'rsm-dashboard-append.mjs' @('--machine', 'ai-01', '--content', 'incident')
            $cli | Should -Not -BeNullOrEmpty
            $cli.refused | Should -BeTrue
            $cli.ok | Should -BeFalse
            $cli.message | Should -Match '#5139'
            $cli.exitCode | Should -Be 2
        }
        It 'the incident post refuses BEFORE the file fallback (no machine file for the alias)' {
            $text = [System.IO.File]::ReadAllText($script:ClassifierPath)
            $iRefused = $text.IndexOf('$cli.refused -eq $true')
            $iFallback = $text.IndexOf('# File fallback - same conventions as Write-MachineDashboardMessage')
            $iRefused | Should -BeGreaterThan 0
            $iFallback | Should -BeGreaterThan 0
            $iRefused | Should -BeLessThan $iFallback -Because 'the refusal branch must come before the file fallback'
        }
        It 'a refused CONTENT is a sentinel (refused, message kept), not $null (#5139 suite)' {
            Set-FakeCli 'rsm-dashboard-append.mjs' $script:ContentRefusalJs
            $cli = Invoke-RsmCliJson 'rsm-dashboard-append.mjs' @('--machine', 'myia-po-2024', '--content', '[ERROR] refuse')
            $cli | Should -Not -BeNullOrEmpty
            $cli.refused | Should -BeTrue
            $cli.ok | Should -BeFalse
            $cli.message | Should -Match 'contenu refus'
            $cli.exitCode | Should -Be 2
        }
        It 'the English decoration (At line:...) is cut from the sentinel message (#5139 suite)' {
            Set-FakeCli 'rsm-dashboard-append.mjs' $script:RefusalEnglishDecorJs
            $cli = Invoke-RsmCliJson 'rsm-dashboard-append.mjs' @('--machine', 'ai-01', '--content', 'incident')
            $cli.refused | Should -BeTrue
            $cli.message | Should -Match '#5139'
            $cli.message | Should -Not -Match 'At line|CategoryInfo'
        }
    }

    Context 'listener startup - a seat under a short alias refuses to run (#5139 suite)' {
        BeforeAll {
            foreach ($t in (Get-FunctionTexts $script:ListenerPath @('Get-MachineAliasRefusal'))) {
                Invoke-Expression $t
            }
            $script:ListenerText = [System.IO.File]::ReadAllText($script:ListenerPath)
            $script:WrapperText = [System.IO.File]::ReadAllText((Join-Path $repoRoot 'scripts/dashboard-scheduler/dashboard-listener-wrapper.ps1'))
        }
        It 'short aliases map to the canonical myia-* id' {
            Get-MachineAliasRefusal 'ai-01' | Should -Be 'myia-ai-01'
            Get-MachineAliasRefusal 'po-2024' | Should -Be 'myia-po-2024'
            Get-MachineAliasRefusal 'web2' | Should -Be 'myia-web2'
        }
        It 'canonical, mixed-case canonical, unknown and empty ids are NOT aliases' {
            Get-MachineAliasRefusal 'myia-po-2024' | Should -BeNullOrEmpty
            Get-MachineAliasRefusal 'MYIA-PO-2023' | Should -BeNullOrEmpty
            Get-MachineAliasRefusal 'unknown-machine' | Should -BeNullOrEmpty
            Get-MachineAliasRefusal '' | Should -BeNullOrEmpty
        }
        It 'the refusal runs at startup before any heartbeat or escalation path and exits 78' {
            $iAlias = $script:ListenerText.IndexOf('Get-MachineAliasRefusal $HeartbeatMachineId')
            $iHeartbeat = $script:ListenerText.IndexOf('$LocalHeartbeatFile = Join-Path $LockDir')
            $iAlias | Should -BeGreaterThan 0
            $iHeartbeat | Should -BeGreaterThan 0
            $iAlias | Should -BeLessThan $iHeartbeat -Because 'an aliased seat must stop before it writes a heartbeat or targets machine-<alias>'
            $script:ListenerText | Should -Match 'exit 78'
        }
        It 'the wrapper stops its chain on exit 78 instead of restarting in a loop' {
            $script:WrapperText | Should -Match '\$exitCode -eq 78'
            $script:WrapperText | Should -Match 'exit 78'
        }
    }

    Context 'classifier caller - Write-MachineDashboardAlert is PLAYED with the sentinel (#5139 suite)' {
        BeforeAll {
            foreach ($t in (Get-FunctionTexts $script:ClassifierPath @('Get-RsmScriptsDir', 'Invoke-RsmCliJson', 'Get-ClassifierStatePath', 'Read-ClassifierIncidentState', 'Save-ClassifierIncidentState', 'Write-MachineDashboardAlert'))) {
                Invoke-Expression $t
            }
            $script:TmpState = Join-Path $script:TmpRsm 'state'
            $script:TmpSharedC = Join-Path $script:TmpRsm 'shared-cls'
        }
        BeforeEach {
            $script:SavedShared = $env:ROOSYNC_SHARED_PATH
            $script:SavedState = $env:CLASSIFIER_STATE_DIR
            $env:ROOSYNC_SHARED_PATH = $script:TmpSharedC
            $env:CLASSIFIER_STATE_DIR = $script:TmpState
            Remove-Item $script:TmpState -Recurse -Force -ErrorAction SilentlyContinue
            Remove-Item $script:TmpSharedC -Recurse -Force -ErrorAction SilentlyContinue
        }
        AfterEach {
            $env:ROOSYNC_SHARED_PATH = $script:SavedShared
            $env:CLASSIFIER_STATE_DIR = $script:SavedState
        }
        It 'a refusal writes NO machine file, records NO incident, and reports the refusal' {
            Set-FakeCli 'rsm-dashboard-append.mjs' $script:RefusalJs
            $out = (Write-MachineDashboardAlert -TargetMachine 'ai-01' -Content '[WARN][FLEET-ALERT] incident' -MessageId 'inc-1') -join "`n"
            $out | Should -Match 'refused the post to machine-ai-01'
            (Get-ChildItem $script:TmpSharedC -Recurse -File -ErrorAction SilentlyContinue) | Should -BeNullOrEmpty -Because 'the file fallback would recreate the refused key'
            Test-Path (Join-Path $script:TmpState 'classifier-incidents.json') | Should -BeFalse -Because 'a refused post must not be recorded as announced'
        }
        It 'control: an outage (exit 1, no verdict) still falls back to the file and records the incident' {
            Set-FakeCli 'rsm-dashboard-append.mjs' $script:FailJs
            $out = (Write-MachineDashboardAlert -TargetMachine 'ai-01' -Content '[WARN][FLEET-ALERT] incident' -MessageId 'inc-1') -join "`n"
            $out | Should -Match 'file fallback'
            Test-Path (Join-Path $script:TmpSharedC 'dashboards/machine-ai-01.md') | Should -BeTrue
            Test-Path (Join-Path $script:TmpState 'classifier-incidents.json') | Should -BeTrue
        }
    }

    Context 'PowerShell 5.1 child - the engine that DECORATES native stderr' {
        # Windows PowerShell 5.1 (une partie de la flotte ; le present fichier
        # tourne sous pwsh 7 sur CI) enveloppe le stderr natif dans un
        # ErrorRecord : "node.exe : <msg>" puis "Au caractere ...", "+ CategoryInfo
        # ...". Le marqueur du refus doit survivre a cette decoration, et la
        # decoration ne doit pas finir dans le journal. Sous pwsh 7 le stderr est
        # brut : ce temoin n'existe que sur un hote Windows (pas de powershell.exe
        # ailleurs) - d'ou le -Skip et le pas CI windows-latest qui le joue.
        BeforeAll {
            $script:HarnessPath = Join-Path $script:TmpRsm 'harness-51.ps1'
            [System.IO.File]::WriteAllText($script:HarnessPath, $script:HarnessPs1, [System.Text.UTF8Encoding]::new($true))
            $script:Log51 = Join-Path $script:TmpRsm 'listener-51.log'
        }
        BeforeEach {
            Remove-Item $script:Log51 -Force -ErrorAction SilentlyContinue
        }
        It 'a refusal keeps its marker through the decoration: NO file, refusal logged, decoration cut' -Skip:($env:OS -ne 'Windows_NT') {
            Set-FakeCli 'rsm-dashboard-append.mjs' $script:RefusalJs
            $dash = Join-Path $script:TmpShared 'dashboards/machine-ai-01.md'
            $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script:HarnessPath -Script $script:ListenerPath -ScriptsDir (Join-Path $script:TmpRsm 'scripts') -LogFile $script:Log51 -Dash $dash -MachineId 'ai-01' -Content '[WARN][LISTENER][#3761] escalation sous 5.1' 2>&1
            $text = ($out | ForEach-Object { "$_" }) -join "`n"
            $text | Should -Match 'ps=5' -Because 'the child must be Windows PowerShell 5.1, the engine that decorates native stderr'
            Test-Path $dash | Should -BeFalse -Because 'the file fallback must not recreate the refused key under 5.1 either'
            $log = [System.IO.File]::ReadAllText($script:Log51)
            $log | Should -Match 'REFUS' -Because 'the refusal must reach the log through the PS 5.1 decoration'
            $log | Should -Match '#5139'
            $log | Should -Not -Match 'CategoryInfo|FullyQualifiedErrorId' -Because 'the PowerShell decoration is noise, it is cut from the log'
        }
        It 'control: a non-zero exit WITHOUT the marker still falls back to the file under 5.1' -Skip:($env:OS -ne 'Windows_NT') {
            Set-FakeCli 'rsm-dashboard-append.mjs' $script:FailJs
            $dash = Join-Path $script:TmpShared 'dashboards/machine-ai-01.md'
            $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script:HarnessPath -Script $script:ListenerPath -ScriptsDir (Join-Path $script:TmpRsm 'scripts') -LogFile $script:Log51 -Dash $dash -MachineId 'ai-01' -Content '[WARN][LISTENER][#3761] panne sous 5.1' 2>&1
            $text = ($out | ForEach-Object { "$_" }) -join "`n"
            $text | Should -Match 'ps=5'
            $text | Should -Match 'posted=\[ai-01:listener:ic-' -Because 'the control proves the child harness CAN write the fallback file'
            Test-Path $dash | Should -BeTrue
        }
    }
}
