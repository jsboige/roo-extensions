<#
.SYNOPSIS
    Behavioural test: the watchdog compares the tool list the relay serves with the
    one of each backend, names what differs, and restarts TBXark alone after two
    runs in a row (#5757).

.DESCRIPTION
    TBXark reads each backend's tool list once, at its own start. On 25/12 a backend
    replaced since then was served with its old parameters (roo-state-manager) and
    with 9 tools instead of 14 (sk-agent), while every probe stayed green.

    The functions are EXTRACTED from the script under test (a copy pasted here could
    diverge) and driven against scripted collaborators:

      - Compare-RouteToolList -> scripted answers per route (one per call, the last
                                 one repeats)
      - Get-RunSecondsLeft    -> scripted run budget, one entry per call
      - docker                -> records the command line, restarts nothing
      - Invoke-WebRequest     -> scripted MCP replies (list reader only)
      - Start-Sleep, Write-Log -> record, wait nothing, write nothing

    The two state files are real files under TestDrive.

.NOTES
    Requires Pester 5+. Runs under Windows PowerShell 5.1 and pwsh 7.
#>

Describe 'mcp-chain-watchdog tool-list guard (3e, #5757)' {

    BeforeAll {
        $scriptPath = Join-Path $PSScriptRoot '..\..\..\scripts\mcp-watchdog\mcp-chain-watchdog.ps1'
        $script:content = Get-Content $scriptPath -Raw

        foreach ($name in @('Get-RelayBackends', 'Get-McpToolList', 'ConvertTo-SchemaText',
                            'Get-ToolListDifference', 'Compare-RouteToolList', 'Invoke-ToolListGuard')) {
            $m = [regex]::Match($script:content, "(?s)function $name \{.*?\n\}")
            if (-not $m.Success) { throw "$name not found in mcp-chain-watchdog.ps1" }
            . ([scriptblock]::Create($m.Value))
        }

        function Get-DeclaredConst {
            param([string]$Name)
            $m = [regex]::Match($script:content, "\`$$Name = (\d+)")
            if (-not $m.Success) { throw "`$$Name not found in mcp-chain-watchdog.ps1" }
            [int]$m.Groups[1].Value
        }
        $script:declaredThreshold    = Get-DeclaredConst 'ToolListMismatchThreshold'
        $script:declaredTimeoutSec   = Get-DeclaredConst 'ToolListTimeoutSec'
        $script:declaredCooldownMin  = Get-DeclaredConst 'RouteRepairCooldownMin'
        $script:declaredWorstCaseSec = Get-DeclaredConst 'RouteRepairWorstCaseSec'
        $routesLine = [regex]::Match($script:content, '(?m)^\$ToolListRoutes = (@\([^\r\n]+\))')
        if (-not $routesLine.Success) { throw '$ToolListRoutes not found' }
        $script:declaredRoutes = @(& ([scriptblock]::Create($routesLine.Groups[1].Value)))

        # A tool list as ConvertFrom-Json gives it to the script.
        function New-Tools {
            param([string]$Json)
            @((ConvertFrom-Json -InputObject $Json).tools)
        }

        $script:hostTools = @'
{"tools":[
 {"name":"roosync_dashboard","description":"host text","inputSchema":{"type":"object",
  "properties":{"action":{"type":"string","enum":["read","append"]},"intercomLimit":{"type":"integer"},"pinned":{"type":"string"}},
  "required":["action"]}},
 {"name":"ping","inputSchema":{"type":"object","properties":{}}}
]}
'@

        $script:same    = @{ Ok = $true;  Difference = '';                                  Detail = 'relay 2 tools, backend 2'; Count = 2 }
        $script:stale   = @{ Ok = $true;  Difference = 'x (parameters missing on relay: pinned)'; Detail = 'relay 2 tools, backend 2'; Count = 2 }
        $script:other   = @{ Ok = $true;  Difference = 'tools missing on relay: diagnostics';     Detail = 'relay 9 tools, backend 14'; Count = 14 }
        $script:broken  = @{ Ok = $false; Difference = '';                                  Detail = 'backend: connection refused'; Count = 0 }

        # Drives one run of the extracted guard. The observation object is called
        # $seen on purpose: the function under test has its own $state, and the
        # stubs resolve their variables dynamically.
        function Invoke-Guard {
            param(
                [object[]]$Rsm = @($script:same),
                [object[]]$Sk = @($script:same),
                [string]$RunMode = 'poll',
                [datetime]$LastRepairAt = [datetime]::MinValue,
                [double[]]$SecondsLeft = @(250),
                [string[]]$PriorRepairs = @(),
                [switch]$NoConfig,
                [string[]]$Relayed = @('roo-state-manager', 'sk-agent'),
                [string]$Dir = "$TestDrive"
            )
            $seen = [pscustomobject]@{ Docker = @(); Logs = @(); SleptSec = 0; BudgetCalls = 0; Compared = @() }
            $queue = @{ 'roo-state-manager' = [System.Collections.ArrayList]@($Rsm); 'sk-agent' = [System.Collections.ArrayList]@($Sk) }
            $script:repairs = @($PriorRepairs)
            $script:alerts = @()
            $script:deferredVerifications = @()

            $Mode                    = $RunMode
            $RelayBaseUrl            = 'http://127.0.0.1:9090'
            $RelayConfigFile         = ''
            $ToolListRoutes          = $script:declaredRoutes
            $ToolListTimeoutSec      = $script:declaredTimeoutSec
            $ToolListMismatchThreshold = $script:declaredThreshold
            $ToolListVerifyCapSec    = 0     # one verification pass: Start-Sleep is a stub
            $ToolListVerifyIntervalSec = 5
            $RouteRepairCooldownMin  = $script:declaredCooldownMin
            $RouteRepairWorstCaseSec = $script:declaredWorstCaseSec
            $lastRouteRepairAt       = $LastRepairAt
            $routeRepairStateFile    = Join-Path $Dir 'route-repair-state.json'
            $toolListStateFile       = Join-Path $Dir 'toollist-guard-state.json'

            function Get-RelayBackends {
                param($ConfigFile)
                if ($NoConfig) { return $null }
                $b = @{}
                foreach ($r in $Relayed) { $b[$r] = @{ Url = "http://127.0.0.1/$r"; Headers = @{}; Filter = $null } }
                $b
            }
            function Compare-RouteToolList {
                param($Route, $Backend)
                $seen.Compared += $Route
                $answer = $queue[$Route][0]
                if ($queue[$Route].Count -gt 1) { $queue[$Route].RemoveAt(0) }
                $answer
            }
            function Get-RunSecondsLeft {
                $i = [math]::Min($seen.BudgetCalls, $SecondsLeft.Count - 1)
                $seen.BudgetCalls++
                $SecondsLeft[$i]
            }
            function docker { $seen.Docker += ($args -join ' ') }
            function Start-Sleep { param($Seconds) $seen.SleptSec += $Seconds }
            function Write-Log { param($Level, $Message) $seen.Logs += "$Level $Message" }

            $verdicts = @(Invoke-ToolListGuard)

            $saved = $null
            if (Test-Path $toolListStateFile) { $saved = Get-Content $toolListStateFile -Raw | ConvertFrom-Json }
            [pscustomobject]@{
                Verdicts = ($verdicts -join ' ')
                Docker   = $seen.Docker
                Logs     = ($seen.Logs -join "`n")
                Compared = $seen.Compared
                Repairs  = @($script:repairs)
                Alerts   = @($script:alerts)
                Deferred = @($script:deferredVerifications)
                State    = $saved
                CooldownWritten = (Test-Path $routeRepairStateFile)
            }
        }
    }

    BeforeEach {
        Get-ChildItem $TestDrive -Filter '*.json' | Remove-Item -Force
    }

    Context 'what counts as a difference' {

        It 'is silent when only the annotations, the key order or the required order differ' {
            $relay = New-Tools @'
{"tools":[
 {"name":"ping","description":"relay text","inputSchema":{"required":[],"properties":{},"type":"object"}},
 {"name":"roosync_dashboard","inputSchema":{"type":"object","required":["action"],
  "properties":{"pinned":{"description":"added","title":"P","type":"string"},"intercomLimit":{"type":"integer","examples":[5]},"action":{"enum":["append","read"],"type":"string"}}}}
]}
'@
            Get-ToolListDifference -BackendTools (New-Tools $script:hostTools) -RelayTools $relay | Should -BeExactly ''
        }

        It 'names the tool and the parameter the relay lacks, and the one that changed (the 25/12 case)' {
            $relay = New-Tools ($script:hostTools -replace ',"pinned":\{"type":"string"\}', '' -replace '"intercomLimit":\{"type":"integer"\}', '"intercomLimit":{"type":"string"}')
            $d = Get-ToolListDifference -BackendTools (New-Tools $script:hostTools) -RelayTools $relay
            $d | Should -BeLike '*roosync_dashboard (*parameters missing on relay: pinned*'
            $d | Should -BeLike '*parameters changed: intercomLimit*'
            $d | Should -Not -BeLike '*ping*'
        }

        It 'names tools missing on either side' {
            $relay = New-Tools '{"tools":[{"name":"ping","inputSchema":{"type":"object","properties":{}}},{"name":"gone","inputSchema":{}}]}'
            $d = Get-ToolListDifference -BackendTools (New-Tools $script:hostTools) -RelayTools $relay
            $d | Should -BeLike '*tools missing on relay: roosync_dashboard*'
            $d | Should -BeLike '*tools only on relay: gone*'
        }

        It 'names a required list that differs' {
            $relay = New-Tools ($script:hostTools -replace '"required":\["action"\]', '"required":["action","pinned"]')
            Get-ToolListDifference -BackendTools (New-Tools $script:hostTools) -RelayTools $relay |
                Should -BeLike '*required `[action,pinned`] on relay, `[action`] on backend*'
        }

        It 'does not take a parameter called description for an annotation' {
            $backend = New-Tools '{"tools":[{"name":"t","inputSchema":{"type":"object","properties":{"o":{"type":"object","properties":{"description":{"type":"string"}}}}}}]}'
            $relay   = New-Tools '{"tools":[{"name":"t","inputSchema":{"type":"object","properties":{"o":{"type":"object","properties":{}}}}}]}'
            Get-ToolListDifference -BackendTools $backend -RelayTools $relay | Should -BeExactly 't (parameters changed: o)'
        }

        It 'sees a parameter renamed by case only' {
            $relay = New-Tools ($script:hostTools -replace '"pinned"', '"Pinned"')
            $d = Get-ToolListDifference -BackendTools (New-Tools $script:hostTools) -RelayTools $relay
            $d | Should -BeLike '*parameters missing on relay: pinned*'
            $d | Should -BeLike '*parameters only on relay: Pinned*'
        }
    }

    Context 'reading the two sides' {

        It 'takes the backends from the relay config, on the loopback, and skips stdio servers' {
            $file = Join-Path $TestDrive 'relay.json'
            Set-Content -Path $file -Encoding utf8 -Value @'
{"mcpProxy":{"options":{"toolFilter":{"mode":"block","list":["secret_tool"]}}},
 "mcpServers":{
  "sk-agent":{"url":"http://host.docker.internal:8100/mcp","headers":{"Authorization":"Bearer k"}},
  "child":{"command":"node"}}}
'@
            $b = Get-RelayBackends -ConfigFile $file
            @($b.Keys) | Should -Be @('sk-agent')
            $b['sk-agent'].Url | Should -BeExactly 'http://127.0.0.1:8100/mcp'
            $b['sk-agent'].Headers['Authorization'] | Should -BeExactly 'Bearer k'
            @($b['sk-agent'].Filter.list) | Should -Be @('secret_tool')
        }

        It 'returns nothing when the config cannot be read' {
            Get-RelayBackends -ConfigFile (Join-Path $TestDrive 'absent.json') | Should -BeNullOrEmpty
        }

        It 'follows every page, keeps the session, and reads an SSE reply as UTF-8' {
            # not $sent: the function under test uses that name
            $calls = [System.Collections.ArrayList]@()
            function Invoke-WebRequest {
                param($Uri, $Method, $Headers, $Body, [switch]$UseBasicParsing, $TimeoutSec)
                [void]$calls.Add(@{ Body = "$Body"; Session = $Headers['mcp-session-id'] })
                $text = '{}'
                if ($Body -like '*tools/list*') {
                    $accent = [char]0x00E9
                    $text = if ($Body -like '*p2*') { 'data: {"jsonrpc":"2.0","id":3,"result":{"tools":[{"name":"second"}]}}' }
                            else { "event: message`ndata: {`"jsonrpc`":`"2.0`",`"id`":2,`"result`":{`"tools`":[{`"name`":`"caf$accent`"}],`"nextCursor`":`"p2`"}}" }
                }
                [pscustomobject]@{
                    Headers = @{ 'Mcp-Session-Id' = 'abc' }
                    Content = ''
                    RawContentStream = [System.IO.MemoryStream]::new([System.Text.Encoding]::UTF8.GetBytes($text))
                }
            }
            $got = Get-McpToolList -Url 'http://127.0.0.1:1/mcp'
            $got.Ok | Should -BeTrue -Because $got.Detail
            @($got.Tools | ForEach-Object { $_.name }) | Should -Be @("caf$([char]0x00E9)", 'second')
            $calls[$calls.Count - 1].Session | Should -BeExactly 'abc'
        }

        It 'reports a reply without a tool list as unreadable' {
            function Invoke-WebRequest {
                param($Uri, $Method, $Headers, $Body, [switch]$UseBasicParsing, $TimeoutSec)
                [pscustomobject]@{ Headers = @{}; Content = '{"jsonrpc":"2.0","id":1,"error":{"code":-1,"message":"no"}}'; RawContentStream = $null }
            }
            $got = Get-McpToolList -Url 'http://127.0.0.1:1/mcp'
            $got.Ok | Should -BeFalse
            $got.Detail | Should -BeLike '*no tool list*'
        }

        It 'applies the relay tool filter to the backend list, and never compares towards an empty backend' {
            $RelayBaseUrl = 'http://relay'; $bearer = 'k'; $ToolListTimeoutSec = 1
            $backendList = New-Tools $script:hostTools
            function Get-McpToolList {
                param($Url, $Headers, $TimeoutSec)
                if ($Url -like 'http://relay/*') { @{ Ok = $true; Tools = @($backendList | Where-Object { $_.name -ne 'ping' }); Detail = '' } }
                else { @{ Ok = $true; Tools = $backendList; Detail = '' } }
            }
            $filtered = Compare-RouteToolList -Route 'r' -Backend @{ Url = 'http://b'; Headers = @{}; Filter = [pscustomobject]@{ mode = 'block'; list = @('ping') } }
            $filtered.Difference | Should -BeExactly ''
            $unfiltered = Compare-RouteToolList -Route 'r' -Backend @{ Url = 'http://b'; Headers = @{}; Filter = $null }
            $unfiltered.Difference | Should -BeExactly 'tools missing on relay: ping'

            $backendList = @()
            $empty = Compare-RouteToolList -Route 'r' -Backend @{ Url = 'http://b'; Headers = @{}; Filter = $null }
            $empty.Ok | Should -BeFalse
            $empty.Detail | Should -BeLike '*lists no tool*'
        }
    }

    Context 'when to restart' {

        It 'covers both relayed backends' {
            $script:declaredRoutes | Should -Be @('roo-state-manager', 'sk-agent')
        }

        It 'does nothing while the lists match' {
            $r = Invoke-Guard
            $r.Verdicts | Should -BeExactly 'roo-state-manager=match(2) sk-agent=match(2)'
            $r.Docker | Should -BeNullOrEmpty
            $r.State.'sk-agent'.mismatches | Should -Be 0
        }

        It 'waits for a second run, then restarts TBXark alone, once, and names what differs' {
            $first = Invoke-Guard -Sk @($script:other)
            $first.Verdicts | Should -BeLike '*sk-agent=differs*'
            $first.Docker | Should -BeNullOrEmpty
            $first.Logs | Should -BeLike '*sk-agent differs on run 1*tools missing on relay: diagnostics*'

            $second = Invoke-Guard -Sk @($script:other, $script:same)
            @($second.Docker) | Should -Be @('restart myia-mcp-proxy')
            $second.Verdicts | Should -BeLike '*sk-agent=recovered*'
            $second.Repairs | Should -Be @('tbxark-restart(tool-list-differs: sk-agent)')
            $second.CooldownWritten | Should -BeTrue
            $second.State.'sk-agent'.mismatches | Should -Be 0
            $second.Alerts | Should -BeNullOrEmpty
        }

        It 'restarts once when both backends are stale' {
            $null = Invoke-Guard -Rsm @($script:stale) -Sk @($script:other)
            $r = Invoke-Guard -Rsm @($script:stale, $script:same) -Sk @($script:other, $script:same)
            @($r.Docker).Count | Should -Be 1
            $r.Verdicts | Should -BeExactly 'roo-state-manager=recovered sk-agent=recovered'
        }

        It 'resets the count when the lists match in between' {
            $null = Invoke-Guard -Rsm @($script:stale)
            $null = Invoke-Guard
            $r = Invoke-Guard -Rsm @($script:stale)
            $r.Verdicts | Should -BeLike 'roo-state-manager=differs*'
            $r.Docker | Should -BeNullOrEmpty
        }

        It 'does not restart again for a difference a restart did not remove, and alerts once' {
            $null = Invoke-Guard -Rsm @($script:stale)
            $failed = Invoke-Guard -Rsm @($script:stale)
            @($failed.Docker).Count | Should -Be 1
            $failed.Verdicts | Should -BeLike 'roo-state-manager=still-differs*'
            $failed.Alerts | Should -Be @('tool-list-differs-after-restart: roo-state-manager')

            foreach ($i in 1..2) {
                $next = Invoke-Guard -Rsm @($script:stale)
                $next.Verdicts | Should -BeLike 'roo-state-manager=persistent*'
                $next.Docker | Should -BeNullOrEmpty
                $next.Alerts | Should -BeNullOrEmpty
            }
        }

        It 'shares the TBXark restart cooldown of the route repairs' {
            $null = Invoke-Guard -Rsm @($script:stale)
            $r = Invoke-Guard -Rsm @($script:stale) -LastRepairAt (Get-Date).AddMinutes(-2)
            $r.Verdicts | Should -BeLike 'roo-state-manager=cooldown*'
            $r.Docker | Should -BeNullOrEmpty
        }

        It 'only says what it would do in dry-run' {
            $null = Invoke-Guard -Rsm @($script:stale) -RunMode 'dry-run'
            $r = Invoke-Guard -Rsm @($script:stale) -RunMode 'dry-run'
            $r.Verdicts | Should -BeLike 'roo-state-manager=dry-run*'
            $r.Docker | Should -BeNullOrEmpty
            $r.Repairs | Should -BeNullOrEmpty
            $r.CooldownWritten | Should -BeFalse
            $r.Logs | Should -BeLike '*DRY-RUN: would docker restart myia-mcp-proxy*roo-state-manager*'
        }

        It 'stays out of a run that already restarted TBXark' {
            $r = Invoke-Guard -Rsm @($script:stale) -PriorRepairs @('tbxark-restart(sk-agent-route-missing)')
            $r.Verdicts | Should -BeLike 'skipped*'
            $r.Compared | Should -BeNullOrEmpty
        }

        It 'neither counts nor restarts when a side cannot be read' {
            $null = Invoke-Guard -Rsm @($script:stale)
            $r = Invoke-Guard -Rsm @($script:broken)
            $r.Verdicts | Should -BeLike 'roo-state-manager=unreadable*'
            $r.Docker | Should -BeNullOrEmpty
            $r.State.'roo-state-manager'.mismatches | Should -Be 1
        }

        It 'compares nothing without the relay config, and marks a route the relay does not have' {
            (Invoke-Guard -NoConfig).Verdicts | Should -BeExactly 'unreadable'
            (Invoke-Guard -Relayed @('roo-state-manager')).Verdicts | Should -BeExactly 'roo-state-manager=match(2) sk-agent=not-relayed'
        }

        It 'skips when the run is short, and defers a restart it has no time for' {
            (Invoke-Guard -SecondsLeft @(10)).Verdicts | Should -BeExactly 'roo-state-manager=skipped sk-agent=skipped'
            $null = Invoke-Guard -Rsm @($script:stale)
            $r = Invoke-Guard -Rsm @($script:stale) -SecondsLeft @(250, 250, 10)
            $r.Verdicts | Should -BeLike 'roo-state-manager=deferred*'
            $r.Docker | Should -BeNullOrEmpty
        }

        It 'records a restart it could not verify, without alerting' {
            $null = Invoke-Guard -Rsm @($script:stale)
            $r = Invoke-Guard -Rsm @($script:stale, $script:broken)
            $r.Verdicts | Should -BeLike 'roo-state-manager=unverified*'
            @($r.Deferred).Count | Should -Be 1
            $r.Alerts | Should -BeNullOrEmpty
        }
    }

    Context 'wiring' {

        It 'is called by the main flow, and its failure does not stop the run' {
            $main = $script:content.Substring($script:content.IndexOf('# ---------- main ----------'))
            $main | Should -Match '(?s)try \{\s*\$toolListVerdicts = @\(Invoke-ToolListGuard\).*?\} catch \{'
        }
    }
}
