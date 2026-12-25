<#
.SYNOPSIS
    Watchdog E2E pour le chain MCP roo-state-manager (bot NanoClaw → mcp-tools.myia.io → TBXark → sparfenyuk).

.DESCRIPTION
    Probe le chain MCP depuis le point de vue du bot :
      1. E2E : POST initialize + VRAI tools/call (roosync_dashboard list) sur
         $baseUrl/roo-state-manager/mcp avec le bearer du bot. Le tool call
        touche GDrive — c'est le chemin exact des bots. Un initialize seul
        répond 200 pendant une panne totale (2026-08-15 : 2,5 jours, 720
        lignes "healthy" pendant que tous les appels échouaient).
      2. Si OK → log minimal (1 ligne) et sortie 0.
      3. Si KO → réparation pleine séquence (un sparfenyuk qui écoute peut
         avoir une instance RSM morte dedans — ne JAMAIS sauter son restart
         sur "port up") : Stop+Start MCP-Proxy-RSM puis docker restart
         myia-mcp-proxy (stale session TBXark #2023), cooldown 15 min.
      3b. Si TBXark rend 404 sur la route RSM alors que sparfenyuk la sert
         lui-même sur :9091 → docker restart myia-mcp-proxy SEUL, avec son
         propre cooldown (10 min). TBXark n'enregistre ses backends qu'au
         démarrage : la séquence pleine le relance avant que le RSM réponde
         quand G: est lent, et la route reste absente (#3205, 23/09).
      3c. Avant tout Stop-ScheduledTask (#3898) : un vrai tools/call envoyé
         DIRECTEMENT à sparfenyuk sur :9091. Il répond → lent, pas mort :
         sparfenyuk n'est pas relancé. Il échoue vite (isError, refus, reset)
         ou le port est fermé → mort : réparation pleine (cas du 15/08
         couvert). MCP-Proxy-RSM relancé il y a < 3 min, par qui que ce
         soit → redémarrage déjà en cours : on n'en empile pas un second.
      3d. À chaque run, chaîne RSM saine ou non : si TBXark rend 404 sur la
         route sk-agent alors que sk-agent répond lui-même sur :8100 → même
         restart TBXark SEUL, même cooldown et même fichier d'état que 3b
         (boot race 11/10 : deux projets compose, TBXark saute la route pour
         de bon). sk-agent muet → alerte, pas de restart.
      3e. À chaque run (#5757) : la liste d'outils servie par TBXark pour
         roo-state-manager et sk-agent est comparée à celle du backend derrière
         (noms et paramètres). TBXark la lit à son démarrage et garde sa copie :
         deux runs de suite en écart → restart TBXark SEUL (même cooldown que
         3b/3d), la ligne de log nomme l'écart. Un écart qu'un restart n'a pas
         fait disparaître est signalé, pas relancé.
      4. Si encore KO après réparation → ALERT (event log).
      5. Télémétrie flotte (#3394) : réparations/alertes ET un heartbeat
         périodique sont postés sur le MACHINE dashboard de l'hôte via la
         chaîne elle-même — best-effort, budget borné, jamais bloquant.

    Conçu pour tourner en SYSTEM via scheduled task "At startup + every 2 min".

.PARAMETER Mode
    'poll' (défaut) : run one shot and exit. 'dry-run' : probe only, never repair.

.PARAMETER BotEnvFile
    Path to NanoClaw .env (for MCP_PROXY_BASE_URL + MCP_PROXY_BEARER).
    Default: D:\nanoclaw\deploy\.env

.PARAMETER LogDir
    Directory for logs. Default: D:\roo-extensions\outputs\mcp-watchdog

.PARAMETER SkAgentRouteUrl
    sk-agent route through TBXark, probed on every run (step 3d). Empty string
    disables the sk-agent check (seat without sk-agent behind TBXark).
    Default: http://127.0.0.1:9090/sk-agent/mcp

.PARAMETER SkAgentBackendUrl
    sk-agent's own streamable-http endpoint (container 'sk-agent', host :8100).
    TBXark is restarted for a missing sk-agent route only while this answers.
    Empty string disables the sk-agent check. Default: http://127.0.0.1:8100/mcp

.PARAMETER RelayBaseUrl
    TBXark base URL for the tool-list comparison (step 3e). Empty string
    disables it. Default: http://127.0.0.1:9090

.PARAMETER RelayConfigFile
    TBXark config.json naming the backend behind each route (step 3e). Default:
    empty, the file is read from the running container myia-mcp-proxy.

.EXAMPLE
    .\mcp-chain-watchdog.ps1
    .\mcp-chain-watchdog.ps1 -Mode dry-run
#>

param(
    [ValidateSet('poll','dry-run')]
    [string]$Mode = 'poll',
    [string]$BotEnvFile = 'D:\nanoclaw\.env',
    [string]$LogDir = 'D:\roo-extensions\outputs\mcp-watchdog',
    [int]$LogRetentionDays = 14,
    # 127.0.0.1 like $lanUrl, not localhost: the sk-agent compose binds
    # 127.0.0.1:8100 only, and localhost may try ::1 first.
    [string]$SkAgentRouteUrl = 'http://127.0.0.1:9090/sk-agent/mcp',
    [string]$SkAgentBackendUrl = 'http://127.0.0.1:8100/mcp',
    [string]$RelayBaseUrl = 'http://127.0.0.1:9090',
    [string]$RelayConfigFile = ''
)

$ErrorActionPreference = 'Continue'
$script:repairs = @()
$script:alerts  = @()
# #3802: repairs whose post-repair verification ran out of run budget before the
# chain answered. Distinct from alerts on purpose — "unverified" is not "down",
# and calling it down is the false alarm this list exists to remove.
$script:deferredVerifications = @()

# ---------- run budget (#3205) ----------
# The schtask stops this run at 5 min (ExecutionTimeLimit in
# install-watchdog-schtask.ps1), and the probe path alone can outlast it:
# 20 s + 60 s (E2E retry) + 20 s + 60 s (LAN retry) = 160 s. Measured on
# 22/09/2026 in watchdog-20260922.log: six runs were cut during the LAN
# retry, so the "unresponsive is not dead" branch below never ran; and the
# repair started at 23:07:37 (local) was cut before it recorded
# lastRepairAt. The next tick found sparfenyuk's port DOWN and ran a second
# full repair two minutes later, despite the 15-min cooldown.
# A step that cannot finish inside the run is not started.
$TaskTimeLimitSec = 290
$RunClock = [System.Diagnostics.Stopwatch]::StartNew()
function Get-RunSecondsLeft { ($TaskTimeLimitSec - 5) - $RunClock.Elapsed.TotalSeconds }
# Stop + 3 s + Start + 10 s + docker restart + the repair-state write: the part
# of a full repair that must NOT be cut (a run killed between Stop and Start
# leaves sparfenyuk stopped; killed before the write it leaves the cooldown
# unarmed -- 22/09, two full repairs 2 min apart). Bounded by design at 5
# (Test-Sparfenyuk's own timeout) + 3 + 10 + 20 (docker restart, which has no
# budget of its own) + the write = 38 s; 50 leaves a real 12 s of slack. Was 75
# while the 15 s settle and the 20 s check sat inside this guard; #3802 moved
# both into Wait-ForPostRepairRecovery, which is resumable -- a run cut during
# it costs nothing (state already written, next tick re-probes) -- so it is not
# budgeted here. The floor this must clear is the previous design's destructive
# allowance, 75 - 35 = 40 s (guard: test-watchdog-slow-vs-dead.ps1).
$RepairWorstCaseSec = 50

# ---------- logging ----------
if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}
$logFile = Join-Path $LogDir ("watchdog-{0}.log" -f (Get-Date -Format 'yyyyMMdd'))

function Write-Log {
    param([string]$Level, [string]$Message)
    $ts = Get-Date -Format 'yyyy-MM-ddTHH:mm:sszzz'
    $line = "{0} [{1,-5}] {2}" -f $ts, $Level, $Message
    Add-Content -Path $logFile -Value $line -Encoding utf8
    Write-Host $line
}

# ---------- read bot config ----------
function Read-EnvValue {
    param([string]$Path, [string]$Key)
    if (-not (Test-Path $Path)) { return $null }
    foreach ($line in Get-Content -Path $Path -Encoding utf8 -ErrorAction SilentlyContinue) {
        if ($line -match "^\s*$([regex]::Escape($Key))\s*=\s*(.+?)\s*$") {
            return $matches[1].Trim('"').Trim("'")
        }
    }
    return $null
}

$baseUrl = Read-EnvValue -Path $BotEnvFile -Key 'MCP_PROXY_BASE_URL'
$bearer  = Read-EnvValue -Path $BotEnvFile -Key 'MCP_PROXY_BEARER'

if ([string]::IsNullOrEmpty($baseUrl)) { $baseUrl = 'https://mcp-tools.myia.io' }

if ([string]::IsNullOrEmpty($bearer)) {
    Write-Log 'ERROR' "Cannot read MCP_PROXY_BEARER from $BotEnvFile — watchdog cannot probe E2E"
    exit 2
}

$e2eUrl = "$baseUrl/roo-state-manager/mcp"

# ---------- probes ----------
$lanUrl = 'http://127.0.0.1:9090/roo-state-manager/mcp'

function Invoke-McpProbe {
    param([string]$Url, [int]$TimeoutSec = 20)

    # 2026-08-15: initialize alone is NOT a health check. The RSM backend's
    # internal instance died (after a GDrive stall) yet it answered initialize
    # 200 + serverInfo in <100ms for 2.5 DAYS while every tool call failed
    # with isError:true + empty text — this watchdog logged 720 "healthy"
    # lines in a single day of full outage. The probe must exercise a REAL
    # tool call that touches the shared state, i.e. exactly what the bots do.
    # Success = HTTP 200 AND the dashboard-list result body AND no top-level
    # MCP isError marker.
    $initBody = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"mcp-watchdog","version":"2.0"}}}'
    $initNote = '{"jsonrpc":"2.0","method":"notifications/initialized"}'
    $callBody = '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"roosync_dashboard","arguments":{"action":"list"}}}'
    $headers = @{
        'Authorization' = "Bearer $bearer"
        'Content-Type'  = 'application/json'
        'Accept'        = 'application/json, text/event-stream'
    }
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        $init = Invoke-WebRequest -Uri $Url -Method Post -Headers $headers -Body $initBody `
                                  -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop
        if ($init.StatusCode -ne 200) {
            $sw.Stop()
            return @{ Ok = $false; Status = $init.StatusCode; LatencyMs = $sw.ElapsedMilliseconds; Body = 'initialize failed' }
        }
        # Session id: present on sparfenyuk (mandatory for tool calls), absent
        # on stateless forwards (TBXark accepts calls without it). Header lookup
        # must be case-insensitive to work on both PS 5.1 and 7.
        $sid = $null
        foreach ($k in @($init.Headers.Keys)) { if ("$k" -ieq 'mcp-session-id') { $sid = $init.Headers[$k]; break } }
        $callHeaders = $headers
        if ($sid) {
            $callHeaders = @{} + $headers
            $callHeaders['mcp-session-id'] = "$sid"
            $null = Invoke-WebRequest -Uri $Url -Method Post -Headers $callHeaders -Body $initNote `
                                      -UseBasicParsing -TimeoutSec 10 -ErrorAction SilentlyContinue
        }
        $resp = Invoke-WebRequest -Uri $Url -Method Post -Headers $callHeaders -Body $callBody `
                                  -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop
        $sw.Stop()
        $content = $resp.Content
        # The healthy dashboard-list body carries "dashboards": [...] — escaped
        # when nested inside the MCP text field, plain at other layers; accept
        # both. The broken backend returns 200 with a top-level "isError":true
        # and empty text, which fails the dashboards marker.
        if ($resp.StatusCode -eq 200 -and $content -match 'dashboards\\{0,2}"\s*:' -and $content -notmatch '"isError"\s*:\s*true') {
            return @{ Ok = $true; Status = 200; LatencyMs = $sw.ElapsedMilliseconds; Body = $content.Substring(0, [Math]::Min(200, $content.Length)) }
        }
        $why = if ($content -match '"isError"\s*:\s*true') { 'toolcall isError:true (backend alive, instance dead)' }
               else { 'toolcall returned no dashboards marker' }
        return @{ Ok = $false; Status = $resp.StatusCode; LatencyMs = $sw.ElapsedMilliseconds; Body = "$why — $($content.Substring(0, [Math]::Min(200, $content.Length)))" }
    } catch {
        $sw.Stop()
        $status = 0
        if ($_.Exception.Response) { $status = [int]$_.Exception.Response.StatusCode }
        # SLOW IS NOT DEAD. A timeout means we stopped waiting -- it says nothing
        # about whether the backend is alive. Measured 2026-08-16 on ai-01:
        # nominal round-trip is 589ms (p50 of 30 probes), yet a probe that took
        # 23_164ms SUCCEEDED, well past this 20s budget. Meanwhile the failure
        # this watchdog was written for -- the RSM instance dead inside a live
        # sparfenyuk -- is FAST: it answers 200 with isError:true in under 100ms.
        # So the discriminating signal is exactly the one a bare Ok=$false threw
        # away, and at 00:48 that cost a full destructive chain restart on a
        # backend that was merely waiting on GDrive.
        #
        # Detected on elapsed time, not on the exception type or message: the
        # messages are localised (this machine logged "Le delai d'attente de
        # l'operation a expire") and the exception class differs between PS 5.1
        # (WebException) and PS 7 (TaskCanceledException). Elapsed time is the
        # one signal that is neither locale- nor version-dependent.
        $budgetMs = [int]($TimeoutSec * 1000 * 0.9)
        $timedOut = ($status -eq 0 -and $sw.ElapsedMilliseconds -ge $budgetMs)
        return @{ Ok = $false; Status = $status; LatencyMs = $sw.ElapsedMilliseconds; TimedOut = $timedOut; Body = $_.Exception.Message }
    }
}

# Retry budget used once a probe has timed out, before concluding the chain is
# down. 3x the normal budget and ~2.5x the slowest round-trip ever observed to
# SUCCEED (23_164ms) -- generous enough that "still nothing after this" is real
# evidence of death rather than evidence of a slow shared drive.
#
# That 2.5x is a property of THIS machine, not of the number. Two reviewers
# measured their own worst SUCCEEDING GDrive round-trip on this PR:
#
#   ai-01    23s  -> 60s is a 2.5x margin
#   web1     54s  -> 60s is a 1.1x margin
#   po-2026  70s  -> 60s is BELOW the slowest success ever seen there
#
# po-2026's number is the one that matters, and it is above the budget: a cold
# read after a G: remount pays cloud lazy-hydration, a cost ai-01 cannot observe
# by construction because nothing hydrates here. On such a host a healthy call
# is classified TimedOut. That is survivable only because of the rule above --
# post-fc663849 a timeout DEFERS the repair instead of performing it, so the
# damage is a WARN every 2 minutes during a long stall, not a chain restart.
#
# So: this figure is not portable, and 60 is not a floor. Anyone deploying this
# watchdog elsewhere has to re-derive it from that host's own slowest success
# (po-2026 recommends >= 90s to cover the measured range). The harness bounds it
# 24..180 rather than pinning 60 precisely so that re-deriving stays cheap.
#
# Left as a constant rather than a parameter on purpose: this watchdog runs on
# ai-01 alone -- both web1 and po-2026 checked their own schtasks and neither
# hosts it -- and a knob for a deployment that does not exist would be an
# abstraction with a single caller. What a future deployer actually needs is not
# a knob but the measurements, so the measurements are what is recorded here.
$SlowRetryTimeoutSec = 60

# ---------- fleet telemetry (#3394) ----------
# Two bus outages (02/09 23:10->00:05Z, 03/09 01:21->01:44Z) were only visible
# through bot anecdotes, and afterwards nobody could tell whether this watchdog
# had even run: its actions lived in a local log and a local Event Log, neither
# of which the fleet reads. These notes go to the MACHINE dashboard of this
# host, through the very chain being guarded, so that:
#   - a repair or an alert becomes fleet-visible within one tick;
#   - a periodic heartbeat proves the watchdog itself is alive -- its own
#     meta-failure (schtask gone or stopped) is otherwise indistinguishable
#     from a healthy quiet chain, which is how 15/08 stayed invisible 2.5 days.
#
# Best-effort ONLY: short per-request budget, one fallback URL, no retry, all
# errors swallowed. The schtask runs under a 5-min ExecutionTimeLimit, and a
# dashboard append can legitimately take ~45 s when the auto-condensation
# fires (measured 01/09/2026); telemetry that can outrun its budget is
# telemetry that gets the repair sequence killed mid-flight.
$FleetNoteTimeoutSec = 8

function Get-FleetNoteAcknowledgement {
    # A dashboard append is NOT acknowledged by HTTP 200. Measured read-only on
    # the real transport (24/11): an unknown tool returns HTTP 200 with a
    # JSON-RPC error, invalid arguments return HTTP 200 with result.isError=true,
    # and a business refusal is result.content[0].text = {success:false,...}.
    # The successful append is that same text with {success:true,action:append}
    # (deduplicated:true is also success: the idempotent retry landed earlier).
    # Anything unrecognised is NOT an acknowledgement: the caller keeps the note
    # queued instead of dropping a [DEGRADED] on a green HTTP status.
    param([Parameter(Mandatory)][object]$Response)
    $fail = { param([string]$Reason) @{ Ok = $false; Reason = $Reason } }
    $text = "$($Response.Content)"
    if ([string]::IsNullOrWhiteSpace($text)) { return (& $fail 'empty response body') }
    if ($text -match '(?m)^data:\s*') {
        $data = @()
        foreach ($line in ($text -split "\r?\n")) { if ($line -match '^data:\s*(.*)$') { $data += $Matches[1] } }
        $text = ($data -join [char]10)
    }
    try { $envelope = $text | ConvertFrom-Json -ErrorAction Stop } catch { return (& $fail 'response is not JSON') }
    if ($envelope.PSObject.Properties['error']) { return (& $fail "JSON-RPC error code=$($envelope.error.code)") }
    if (-not $envelope.PSObject.Properties['result']) { return (& $fail 'JSON-RPC response has no result') }
    if ($envelope.result.PSObject.Properties['isError'] -and $envelope.result.isError) { return (& $fail 'MCP result isError:true') }
    $parts = @(@($envelope.result.content) | Where-Object { $_ -and $_.PSObject.Properties['text'] -and $_.text })
    if ($parts.Count -eq 0) { return (& $fail 'MCP result has no text content') }
    # #4921: the server appends footers to this text -- "\n\n[<stopwatch> tool NNms]"
    # (injectDuration) and "[NOTIF] ..." lines -- so a successful append is not
    # pure JSON. When the text opens on JSON, the object is the longest prefix
    # that ends on a '}' and parses: candidates are tried from the last '}'
    # backwards, so a brace inside a later footer cannot hide the object. A
    # text that does not open on JSON is still refused, never parsed out of
    # its prose.
    $toolText = "$($parts[0].text)"
    $tool = $null
    try { $tool = $toolText | ConvertFrom-Json -ErrorAction Stop } catch { }
    if ($null -eq $tool -and $toolText.TrimStart().StartsWith('{')) {
        $open = $toolText.IndexOf('{')
        $close = $toolText.LastIndexOf('}')
        $tries = 0
        while ($null -eq $tool -and $close -gt $open -and $tries -lt 32) {
            try { $tool = $toolText.Substring($open, $close - $open + 1) | ConvertFrom-Json -ErrorAction Stop } catch { }
            $close = $toolText.LastIndexOf('}', $close - 1)
            $tries++
        }
    }
    if ($null -eq $tool) { return (& $fail 'tool result text is not JSON') }
    if ($tool.PSObject.Properties['success'] -and $tool.success -and $tool.action -eq 'append') {
        return @{ Ok = $true; Deduplicated = [bool]$tool.deduplicated }
    }
    return (& $fail 'dashboard tool did not acknowledge an append')
}

function Publish-FleetNote {
    param([string]$Level, [string]$Text, [string]$Type = 'machine', [string]$Workspace = 'roo-extensions')
    # #4897: the escalation organ (degraded-escalation.md) reads the WORKSPACE
    # dashboards of the seat, not its machine dashboard. Declarations
    # ([DEGRADED]/[REPAIRED], first token of the body) are therefore published
    # with -Type workspace; everything else stays on the machine dashboard.
    $initBody = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"mcp-watchdog","version":"2.1"}}}'
    # Idempotence (#3276) : la cle identifie LA note (hote + niveau + empreinte
    # du texte + bucket de 15 min), pas la TENTATIVE. Un append dont le
    # messageId existe deja est SAUTE par le serveur (deduplicated:true). Deux
    # doublons meurtris sur un canal que 7 machines lisent (revues po-2023 F1
    # + ai-01 03/09, mesures 57 notes/9h) :
    #   - le fallback e2e->LAN re-ecrit la meme note quand la 1re route time-out
    #     apres l'ecriture serveur (WRITE-FIRST, dashboard.ts:3428) ;
    #   - les ticks de 2 min d'un incident en cooldown (15 min) convergent dans
    #     le meme bucket : 8 notes identiques par incident -> 1 ligne.
    # Si l'ecriture a echoue avant le serveur, l'id de la tentative suivante
    # n'existe pas : le retry ecrit normalement.
    $epoch = [datetime]::UtcNow - [datetime]::new(1970, 1, 1, 0, 0, 0, [datetimekind]::Utc)
    $bucket = [int][math]::Floor($epoch.TotalSeconds / 900)
    # #4897: a queued escalation declaration carries its own id in an `id:` body
    # line. That id is the note's key whatever the bucket, so a retry after a
    # refused publish keeps ONE messageId for the whole episode. It is read
    # here, before the key is set ONCE below: the routes below must share it.
    $declaredId = $null
    if ($Text -match '\bid: (watchdog-[A-Za-z0-9-]+)') { $declaredId = $matches[1] }
    $digestId = $null
    if (-not $declaredId) {
        $md5 = [System.Security.Cryptography.MD5]::Create()
        try {
            $digestBytes = $md5.ComputeHash([System.Text.Encoding]::UTF8.GetBytes("$Level|$Text"))
        } finally { $md5.Dispose() }
        $digest = [System.BitConverter]::ToString($digestBytes).Replace('-', '').Substring(0, 12)
        $digestId = "watchdog-$env:COMPUTERNAME-$Level-$digest-$bucket"
    }
    $fleetNoteId = if ($declaredId) { $declaredId } else { $digestId }
    $arguments = @{
        action     = 'append'
        type       = $Type
        tags       = @($Level, 'mcp-chain-watchdog')
        content    = $Text
        messageId  = $fleetNoteId
    }
    if ($Type -eq 'workspace') { $arguments.workspace = $Workspace }
    $payload = @{
        jsonrpc = '2.0'
        id      = 3
        method  = 'tools/call'
        params  = @{
            name      = 'roosync_dashboard'
            arguments = $arguments
        }
    } | ConvertTo-Json -Depth 6 -Compress
    $headers = @{
        'Authorization' = "Bearer $bearer"
        'Content-Type'  = 'application/json'
        'Accept'        = 'application/json, text/event-stream'
    }
    foreach ($url in @($e2eUrl, $lanUrl)) {
        try {
            $init = Invoke-WebRequest -Uri $url -Method Post -Headers $headers -Body $initBody `
                                      -UseBasicParsing -TimeoutSec $FleetNoteTimeoutSec -ErrorAction Stop
            $sid = $null
            foreach ($k in @($init.Headers.Keys)) { if ("$k" -ieq 'mcp-session-id') { $sid = $init.Headers[$k]; break } }
            $callHeaders = $headers
            if ($sid) {
                $callHeaders = @{} + $headers
                $callHeaders['mcp-session-id'] = "$sid"
                $null = Invoke-WebRequest -Uri $url -Method Post -Headers $callHeaders `
                                          -Body '{"jsonrpc":"2.0","method":"notifications/initialized"}' `
                                          -UseBasicParsing -TimeoutSec $FleetNoteTimeoutSec -ErrorAction SilentlyContinue
            }
            $resp = Invoke-WebRequest -Uri $url -Method Post -Headers $callHeaders -Body $payload `
                                      -UseBasicParsing -TimeoutSec $FleetNoteTimeoutSec -ErrorAction Stop
            $ack = Get-FleetNoteAcknowledgement -Response $resp
            if (-not $ack.Ok) {
                Write-Log 'WARN' "fleet note not acknowledged on this route ($Level): $($ack.Reason)"
                continue
            }
            Write-Log 'INFO' "fleet note posted to $Type dashboard ($Level)"
            return $true
        } catch {
            continue
        }
    }
    Write-Log 'WARN' 'fleet note NOT posted (chain down or slow) — telemetry is best-effort, continuing'
    return $false
}

function Test-E2E { Invoke-McpProbe -Url $e2eUrl -TimeoutSec 20 }

function Test-Lan { Invoke-McpProbe -Url $lanUrl -TimeoutSec 20 }

function Test-UrlIsLocalHop {
    <#
    .SYNOPSIS
        True when a probe URL resolves to this very machine.
    .DESCRIPTION
        Used to decide whether the differential (e2e vs LAN) verdict means
        anything at all. Comparing the URL STRINGS -- which is what this script
        did until 2026-08-16 -- answers a different question: on ai-01,
        MCP_PROXY_BASE_URL is http://host.docker.internal:9090, and
        host.docker.internal resolves to 192.168.0.47, which IS ai-01. The two
        probes then traverse the identical hop while differing as text, and the
        verdict built on that difference blamed a machine that is not even in
        the path: at 00:50:33 it logged "wedge is upstream of ai-01 (IIS/ARR on
        po-2023)" for a stall entirely local to this host.
    #>
    param([Parameter(Mandatory)][string]$Url)

    try {
        $u = [Uri]$Url
        $targets = @([System.Net.Dns]::GetHostAddresses($u.Host) | ForEach-Object { $_.IPAddressToString })
        if (-not $targets) { return $false }
        $mine = @([System.Net.Dns]::GetHostAddresses([System.Net.Dns]::GetHostName()) | ForEach-Object { $_.IPAddressToString })
        foreach ($t in $targets) {
            if ($t -eq '127.0.0.1' -or $t -eq '::1' -or ($mine -contains $t)) { return $true }
        }
        return $false
    } catch {
        # Unresolvable: say "not local" rather than guess. The caller only uses
        # this to GRANT the upstream-wedge verdict, so the cautious answer is
        # the one that does not manufacture a second hop out of a DNS failure.
        return $false
    }
}

# The differential verdict is only meaningful when the e2e probe actually leaves
# this machine. If both ends land here, they are one hop and one failure.
$probesAreDistinctHops = -not ((Test-UrlIsLocalHop -Url $e2eUrl) -and (Test-UrlIsLocalHop -Url $lanUrl))

function Test-Sparfenyuk {
    try {
        $response = Invoke-WebRequest -Uri 'http://127.0.0.1:9091/status' -UseBasicParsing -TimeoutSec 5 -ErrorAction Stop
        return ($response.StatusCode -eq 200)
    } catch {
        return $false
    }
}

function Test-TbxarkPort {
    try {
        $tcp = Test-NetConnection -ComputerName '127.0.0.1' -Port 9090 -WarningAction SilentlyContinue -InformationLevel Quiet
        return $tcp
    } catch {
        return $false
    }
}

# Does sparfenyuk itself serve the RSM route? Asked on :9091 directly, around
# TBXark. An initialize, not a tool call: it asks whether the route exists, not
# whether the RSM behind it is healthy -- the E2E and LAN probes answer that.
# Measured on ai-01 23/09: 200 in 183 ms for roo-state-manager, 404 in 43 ms
# for an unknown server name on the same port, so the answer tells the route
# apart, not just the port.
function Test-SparfenyukRoute {
    $body = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"mcp-watchdog-route","version":"1"}}}'
    $headers = @{ 'Content-Type' = 'application/json'; 'Accept' = 'application/json, text/event-stream' }
    try {
        $r = Invoke-WebRequest -Uri 'http://127.0.0.1:9091/servers/roo-state-manager/mcp' -Method Post -Headers $headers -Body $body `
                               -UseBasicParsing -TimeoutSec 10 -ErrorAction Stop
        return ($r.StatusCode -eq 200)
    } catch {
        return $false
    }
}

# HTTP status of one bare MCP initialize: 200 served, 401 refused by an auth
# gate, 404 no such route, 0 no HTTP answer at all (refused, reset, timeout).
# No session is continued and no tool is called: this runs on every tick, and a
# tools/call every 2 min would land in sk-agent's usage telemetry (#1387) as
# traffic nobody made. That telemetry note no longer applies to the sk-agent
# ROUTE, which continues to a real tools/call below (#4197): initialize alone
# was proven blind on 11-12/10 -- the proxy answered it 200 from its cached
# session for 12 h while every real call failed.
function Get-McpInitializeStatus {
    param([Parameter(Mandatory)][string]$Url, [string]$Bearer, [int]$TimeoutSec = 10)
    $body = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"mcp-watchdog-route","version":"1"}}}'
    $headers = @{ 'Content-Type' = 'application/json'; 'Accept' = 'application/json, text/event-stream' }
    if ($Bearer) { $headers['Authorization'] = "Bearer $Bearer" }
    try {
        $r = Invoke-WebRequest -Uri $Url -Method Post -Headers $headers -Body $body `
                               -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop
        return [int]$r.StatusCode
    } catch {
        if ($_.Exception.Response) { return [int]$_.Exception.Response.StatusCode }
        return 0
    }
}

# Real tool call through the sk-agent route (#4197, incident 11-12/10): the
# proxy served initialize 200 from its cached session for 12 h while the
# container behind it had been recycled -- every session-bound call failed
# ("Missing session ID", proxy log "MCP Ping failed count=1455"), and the
# initialize-only probe above logged 'ok' every 2 min through the whole outage.
# This is the same "REAL tool call" principle Invoke-McpProbe applies to the
# RSM chain since 2026-08-15: initialize -> notifications/initialized ->
# tools/call list_agents, carrying the Mcp-Session-Id the route returned. The
# call touches no model (list_agents is metadata), and its clientInfo names the
# watchdog, so what lands in sk-agent's telemetry is attributable, not "traffic
# nobody made". Success = every leg answers, the call is HTTP 200, and the body
# carries no JSON-RPC "error" and no MCP "isError":true.
function Invoke-SkAgentRouteRealCall {
    # Returns @{ Ok; InitStatus; CallStatus; Detail } -- InitStatus is the
    # initialize leg alone (the blind signal of 11-12/10, kept for the log),
    # CallStatus the tools/call leg, Detail a short never-secret why.
    param([Parameter(Mandatory)][string]$Url, [string]$Bearer, [int]$TimeoutSec = 10)
    $initBody = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"mcp-watchdog-skagent-real","version":"1"}}}'
    $initNote = '{"jsonrpc":"2.0","method":"notifications/initialized"}'
    $callBody = '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"list_agents","arguments":{}}}'
    $headers = @{ 'Content-Type' = 'application/json'; 'Accept' = 'application/json, text/event-stream' }
    if ($Bearer) { $headers['Authorization'] = "Bearer $Bearer" }
    try {
        $init = Invoke-WebRequest -Uri $Url -Method Post -Headers $headers -Body $initBody `
                                  -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop
        $initStatus = [int]$init.StatusCode
    } catch {
        if ($_.Exception.Response) { $initStatus = [int]$_.Exception.Response.StatusCode } else { $initStatus = 0 }
        return @{ Ok = $false; InitStatus = $initStatus; CallStatus = 0; Detail = "initialize failed: http-$initStatus" }
    }
    if ($initStatus -ne 200) {
        return @{ Ok = $false; InitStatus = $initStatus; CallStatus = 0; Detail = "initialize http-$initStatus" }
    }
    # Session id: mandatory on the sk-agent leg. When the proxy serves
    # initialize from a cached session it may still return one; when it does
    # not, the tools/call below fails with "Missing session ID" -- exactly the
    # 11-12/10 signature, so the call is sent regardless and the failure is
    # kept as the signal. Header lookup is case-insensitive (PS 5.1 vs 7).
    $sid = $null
    foreach ($k in @($init.Headers.Keys)) { if ("$k" -ieq 'mcp-session-id') { $sid = $init.Headers[$k]; break } }
    $callHeaders = $headers
    if ($sid) {
        $callHeaders = @{} + $headers
        $callHeaders['mcp-session-id'] = "$sid"
        $null = Invoke-WebRequest -Uri $Url -Method Post -Headers $callHeaders -Body $initNote `
                                  -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction SilentlyContinue
    }
    try {
        $resp = Invoke-WebRequest -Uri $Url -Method Post -Headers $callHeaders -Body $callBody `
                                  -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop
    } catch {
        $callStatus = 0
        if ($_.Exception.Response) { $callStatus = [int]$_.Exception.Response.StatusCode }
        $msg = "tools/call failed: http-$callStatus $($_.Exception.Message)"
        return @{ Ok = $false; InitStatus = $initStatus; CallStatus = $callStatus; Detail = $msg.Substring(0, [Math]::Min(160, $msg.Length)) }
    }
    $content = "$($resp.Content)"
    if ($resp.StatusCode -eq 200 -and $content -notmatch '"error"\s*:' -and $content -notmatch '"isError"\s*:\s*true' -and $content.Length -gt 0) {
        return @{ Ok = $true; InitStatus = $initStatus; CallStatus = [int]$resp.StatusCode; Detail = $content.Substring(0, [Math]::Min(80, $content.Length)) }
    }
    $why = if ($content -match '"error"\s*:') { 'tools/call jsonrpc error member' }
           elseif ($content -match '"isError"\s*:\s*true') { 'tools/call isError:true' }
           else { 'tools/call empty body' }
    return @{ Ok = $false; InitStatus = $initStatus; CallStatus = [int]$resp.StatusCode; Detail = "$why — $($content.Substring(0, [Math]::Min(120, $content.Length)))" }
}

# ---------- dead vs slow, before restarting sparfenyuk (#3898) ----------
# Measured on ai-01, 23/09 -> 28/09: proxy.log recorded 85 starts of mcp-proxy
# and 0 "exited with code". sparfenyuk never died on its own; every "death" was
# a Stop+Start of MCP-Proxy-RSM on a live process, by one of two actors:
#   - NanoClaw's watchdog-tbxark.ps1 (lane nanoclaw, every 5 min on :x0/:x5),
#     which restarts the whole stack when its tools/call exceeds 40 s. 73 of
#     the 91 TBXark -32603 "failed to send request" failures logged here since
#     14/09 fell within 10 s after one of its restarts: its Stop cuts the
#     connections TBXark holds to sparfenyuk, under our in-flight probe;
#   - this watchdog, which read that -32603 as a death and ran a second full
#     repair right behind it (55 of its 99 full repairs since 14/09).
# The "port-was-down" label that named the regression was Test-Sparfenyuk's
# /status within 5 s, sampled on a stack that was busy or already restarting.
#
# So before any Stop-ScheduledTask the backend is asked directly on :9091,
# around TBXark, with a real tool call (Invoke-McpProbe, the E2E probe):
#   'booting'      MCP-Proxy-RSM started < $RestartInFlightSec ago, by anyone:
#                  a restart is in flight, a second one would only restart it;
#   'port-down'    nothing listens on :9091                        -> repair;
#   'dead'         the call fails fast (isError:true, refused, reset) -> repair.
#                  This is 15/08: listener up, RSM child dead, init 200, every
#                  call isError in < 100 ms;
#   'slow'         the call answers: sparfenyuk is alive, it is NOT restarted;
#   'unresponsive' the call spends its whole budget: deferred, like the LAN
#                  timeout below -- unresponsive is not dead;
#   'no-time'      the direct probe does not fit in the run: deferred.
$directUrl = 'http://127.0.0.1:9091/servers/roo-state-manager/mcp'
# The E2E retry budget. The slow-but-alive answers of 27-28/09 took 42-51 s
# through TBXark.
$DirectProbeTimeoutSec = 60
# A restarted stack answers again after ~100-110 s (cold start measured 22/09;
# NanoClaw's sequence waits up to 100 s for :9091 before restarting TBXark).
# 180 s covers that, and delays a genuine repair by one tick at most.
$RestartInFlightSec = 180
# Another actor's restart is Stop, 2 s, Start: a port found closed inside that
# gap is re-read once, after this settle, before it is called down.
$PortDownSettleSec = 5

function Test-SparfenyukListening {
    # The socket table, not /status: /status is served by the same process as
    # the tool calls, and times out with them when the backend is only busy.
    try {
        return (@(Get-NetTCPConnection -LocalPort 9091 -State Listen -ErrorAction Stop).Count -gt 0)
    } catch {
        return $false
    }
}

function Get-SparfenyukRestartAgeSec {
    # Seconds since MCP-Proxy-RSM was last started, whoever started it.
    # Unreadable -> "no restart in flight", which is the behaviour before #3898.
    try {
        $info = Get-ScheduledTaskInfo -TaskName 'MCP-Proxy-RSM' -ErrorAction Stop
        return ((Get-Date) - $info.LastRunTime).TotalSeconds
    } catch {
        return [double]::MaxValue
    }
}

function Get-SparfenyukRestartLabel {
    param([bool]$StatusOk, [bool]$Listening)
    if ($StatusOk)  { return 'sparfenyuk-restart(port-was-up-instance-dead)' }
    if ($Listening) { return 'sparfenyuk-restart(status-timeout-port-listening)' }
    return 'sparfenyuk-restart(port-was-down)'
}

function Get-SparfenyukVerdict {
    # Returns @{ Verdict = one of the six above; Probe = the direct probe
    # result, $null when none ran }. Restarts nothing: the caller decides.
    if ((Get-SparfenyukRestartAgeSec) -lt $RestartInFlightSec) { return @{ Verdict = 'booting'; Probe = $null } }
    if (-not (Test-SparfenyukListening)) {
        Start-Sleep -Seconds $PortDownSettleSec
        if ((Get-SparfenyukRestartAgeSec) -lt $RestartInFlightSec) { return @{ Verdict = 'booting'; Probe = $null } }
        if (-not (Test-SparfenyukListening)) { return @{ Verdict = 'port-down'; Probe = $null } }
    }
    if ((Get-RunSecondsLeft) -lt ($DirectProbeTimeoutSec + 10)) { return @{ Verdict = 'no-time'; Probe = $null } }
    $p = Invoke-McpProbe -Url $directUrl -TimeoutSec $DirectProbeTimeoutSec
    if ($p.Ok)       { return @{ Verdict = 'slow'; Probe = $p } }
    if ($p.TimedOut) { return @{ Verdict = 'unresponsive'; Probe = $p } }
    # A restart that starts during the probe kills the port holder under it
    # (run-proxy.cmd taskkills :9091 before binding): a reset, not a death.
    if ((Get-SparfenyukRestartAgeSec) -lt $RestartInFlightSec) { return @{ Verdict = 'booting'; Probe = $p } }
    return @{ Verdict = 'dead'; Probe = $p }
}

# ---------- latency baseline watch (#3404) ----------
# The 24/08 regression (median 277 ms -> ~4 340 ms, 13x, stable 10 days) was
# invisible because the ONLY slowness signal was the absolute 20 s budget --
# 33x the then-nominal. A step of 13x fits entirely in that blind spot. The
# guard below watches the property that actually moved: TODAY's median vs the
# trailing baseline of the previous 7 full days, computed from this watchdog's
# OWN logs -- no hardcoded nominal anywhere (the "~600ms" engraved at commit
# 33acef1e was true when written and false by 7x eleven days later).
#
# Threshold 3x on DAILY MEDIANS: the healthy spread observed 20-23/08 was
# 252-495 ms (max/min ~2x), so 3x on medians (n ~ 700/day) cannot fire on
# ordinary variance -- while the step to catch was 7-15x. Reconstructed
# against the real logs: this guard fires at midday on 24/08, ten days
# before a human noticed.
#
# REPORT-ONLY by design: whether a new latency regime is acceptable is a
# human call, and re-anchoring the baseline programmatically is exactly the
# "engrave the regression as the new nominal" move #3404 forbids.
$LatencyShiftRatioThreshold  = 3
$LatencyShiftMinSamples      = 50   # per-day gate: a handful of probes is noise
$LatencyShiftMinBaselineDays = 3    # of the last 7 full days
$LatencyShiftRealertHours    = 12   # one fleet note per half-day while it persists

function Get-ProbeMedianForDate {
    param([string]$Dir, [string]$DayStamp)
    # Both healthy line shapes count (issue #3404 reproduction):
    #   "E2E chain healthy (REAL tool call, latency=Nms)"
    #   "E2E chain healthy but SLOW (REAL tool call, latency=Nms) ..."
    $f = Join-Path $Dir "watchdog-$DayStamp.log"
    if (-not (Test-Path $f)) { return $null }
    $lat = @()
    foreach ($line in (Get-Content -Path $f -ErrorAction SilentlyContinue)) {
        # Named group on purpose: an optional capture before it ("but SLOW ")
        # shifts positional indices between the two line shapes.
        if ($line -match 'E2E chain healthy (but SLOW )?\(REAL tool call, latency=(?<lat>\d+)ms') {
            $lat += [int]$Matches['lat']
        }
    }
    if ($lat.Count -lt $LatencyShiftMinSamples) { return $null }
    $sorted = @($lat | Sort-Object)
    return [int]$sorted[[int][math]::Floor(($sorted.Count - 1) / 2)]
}

function Test-LatencyShift {
    <#
    .SYNOPSIS
        Returns a chain-latency-regression alert string when today's median
        probe latency is >= 3x the trailing 7-day baseline median, else $null.
    .DESCRIPTION
        Baseline = per-day medians of the previous 7 FULL days (>= 3 of them
        with >= 50 probes each, else no verdict -- silence over guessing).
        Today counts only once it has >= 50 probes (midday on a 2-min tick).
        Re-alerts at most every $LatencyShiftRealertHours while the shift
        persists (state file), so a sustained regression stays visible on the
        machine dashboard without flooding it.
    #>
    $stateFile = Join-Path $LogDir 'latency-shift-state.json'
    $lastAlertAt = [datetime]::MinValue
    if (Test-Path $stateFile) {
        try { $lastAlertAt = [datetime](Get-Content $stateFile -Raw | ConvertFrom-Json).lastAlertAt } catch { }
    }
    if (((Get-Date) - $lastAlertAt).TotalHours -lt $LatencyShiftRealertHours) { return $null }

    $todayMedian = Get-ProbeMedianForDate -Dir $LogDir -DayStamp (Get-Date).ToString('yyyyMMdd')
    if ($null -eq $todayMedian) { return $null }

    $baselineVals = @()
    for ($i = 1; $i -le 7; $i++) {
        $m = Get-ProbeMedianForDate -Dir $LogDir -DayStamp ((Get-Date).Date.AddDays(-$i).ToString('yyyyMMdd'))
        if ($null -ne $m) { $baselineVals += $m }
    }
    if ($baselineVals.Count -lt $LatencyShiftMinBaselineDays) { return $null }
    $sorted = @($baselineVals | Sort-Object)
    $baselineMedian = [int]$sorted[[int][math]::Floor(($sorted.Count - 1) / 2)]
    if ($baselineMedian -le 0) { return $null }

    if ($todayMedian -ge [int]($baselineMedian * $LatencyShiftRatioThreshold)) {
        @{ lastAlertAt = (Get-Date).ToString('o') } | ConvertTo-Json | Set-Content -Path $stateFile -Encoding utf8
        # Constant text on purpose (#3404 residual, cf #3276): embedding the
        # live latency changes the digest every tick and defeats the 15-min
        # messageId bucket. Numbers live in the local watchdog log.
        return "chain-latency-regression: today's median >= ${LatencyShiftRatioThreshold}x trailing 7-day baseline (details in local watchdog log)"
    }
    return $null
}

# ---------- repair actions are inlined in the main flow below ----------

# ---------- post-repair verification (#3802) ----------
# A repair is followed by a RE-PROBE loop, never a fixed wait. Measured 22/09
# (nanoclaw 22:24Z + 23/09 04:43Z): the 22:09 full repair held -- BUS-OK at
# 22:15 after a ~109 s cold start -- yet the runs that repaired at 21:48 and
# 22:10 re-probed after the fixed 15 s settle and emitted
# 'e2e-still-down-after-full-repair' on a chain that was merely still booting.
# Two false alarms per repair window, each one drowning a real outage when it
# comes.
#
# Ceiling 150 s (approved scope, RX37): the loop stops the moment the chain
# answers, so a fast recovery (TBXark-only restart) costs a single probe.
#
# Budget, recomputed against the schtask's 5-min ExecutionTimeLimit:
#   - the destructive sequence is what must not be cut, and the guards above
#     now budget exactly that (50 s / 30 s, was 75 s / 55 s);
#   - each probe costs <= 20 s (Test-E2E's own timeout); the loop never starts
#     a probe it cannot finish before Get-RunSecondsLeft runs out, keeping a
#     10 s margin for the log + telemetry tail;
#   - when the run budget ends the wait early the verdict is DEFERRED, not
#     'still down': the repair is already recorded (state written before the
#     wait) and the next tick, 2 min later, re-probes a chain that has had the
#     time to boot. Alerting on a truncated wait would rebuild the exact false
#     alarm this change removes.
# The 150 s ceiling is a bound of last resort, and with the task's
# ExecutionTimeLimit raised to 5 min (Q13, install-watchdog-schtask.ps1) it is
# now the BINDING bound: the run budget is ~285 s, one probe plus one interval
# costs ~35 s, so the loop would otherwise re-probe for ~7 intervals -- the cap
# keeps a longer limit from turning one probe into an unbounded wait. The run
# budget still ends the wait first when a tick starts late or the earlier
# phases ate the clock; the verdict is DEFERRED in that case, never 'still down'.
# What this changes, measured against the 22/09 runs: two probes ~35 s apart
# instead of a single one at 15 s, and -- the decisive part -- a DEFERRED
# verdict instead of a DOWN verdict on a chain that has not finished booting.
# A chain that needs the ~100 s cold start now completes its re-check INSIDE
# the same run (repair + wait ~100 s + probe well under the 285 s budget); the
# NEXT tick (2 min later, repair on cooldown) remains the backstop when the
# wait was cut.
$PostRepairProbeCapSec = 150
$PostRepairProbeIntervalSec = 15
$PostRepairProbeCostSec = 20
function Wait-ForPostRepairRecovery {
    # Returns @{ Result = <probe result, $null when no probe could fit>;
    #            Deferred = $true when the RUN BUDGET, not the chain, ended the
    #            wait; WaitedSec = wall seconds spent here }.
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    while ($true) {
        if ((Get-RunSecondsLeft) -lt ($PostRepairProbeCostSec + 10)) {
            return @{ Result = $null; Deferred = $true; WaitedSec = [int]$sw.Elapsed.TotalSeconds }
        }
        $r = Test-E2E
        if ($r.Ok) {
            return @{ Result = $r; Deferred = $false; WaitedSec = [int]$sw.Elapsed.TotalSeconds }
        }
        if ($sw.Elapsed.TotalSeconds -ge $PostRepairProbeCapSec) {
            return @{ Result = $r; Deferred = $false; WaitedSec = [int]$sw.Elapsed.TotalSeconds }
        }
        Start-Sleep -Seconds $PostRepairProbeIntervalSec
    }
}

# ---------- sk-agent route through TBXark (3d, boot race 11/10) ----------
# TBXark (compose project 'docker') and sk-agent (compose project 'sk-agent',
# streamable-http on :8100) are two compose projects, so depends_on cannot
# order them. At a reboot TBXark comes up first, finds :8100 closed, skips the
# backend and never retries: /sk-agent/mcp answers 404 for good while sk-agent
# is healthy. On 11/10 the NanoClaw bot, which health-checks that route,
# crash-looped for ~11 h; a TBXark restart brought the route back in ~10 s.
# The RSM probes never touch that route, and the RSM chain was healthy that
# day, so 3b was never reached: this check runs on every tick, whatever the
# RSM verdict.
#
# Same repair as 3b, with the SAME cooldown and state file: both restart the
# one TBXark, which drops every session it carries, so together they restart
# it at most once per $RouteRepairCooldownMin.
#
# Measured on ai-01 11/10, no credentials sent: TBXark answers 401 on a route
# it registered and 404 on one it did not, in ~2 ms (it routes before it
# authenticates), so 404 means "not registered", not "refused". sk-agent
# answers 401 on :8100 -- its own bearer gate, in front of every path but
# /healthz: the server is up, and TBXark, which holds its key, will register
# it. A closed port (0) is the boot state itself; restarting TBXark then would
# only skip the backend again. The backend probe carries no bearer: the TBXark
# token is not sk-agent's, and is never sent to it.
$SkAgentProbeTimeoutSec = 10
# TBXark answers again ~10 s after a docker restart (11/10); the cap covers a
# slow start, and the run budget ends the wait first when the tick is late.
$SkAgentVerifyCapSec = 60
$SkAgentVerifyIntervalSec = 5
# #4197 (incident 11-12/10): a real-call failure only repairs after N
# consecutive failing ticks (~6 min at one tick / 2 min). Through that whole
# signature the route answers initialize 200, so one flaky call must not
# restart TBXark, which drops every session it carries.
$SkAgentRealCallFailThreshold = 3
# 'ok' is logged at INFO at most once per hour. The 11-12/10 hole was a
# SILENT log — initialize-only 'ok' logged nothing, so a dead check could not
# be told apart from a healthy one. One line per hour proves the check lives.
$SkAgentOkLogPeriodMin = 60

# ---------- #4897: one escalation per episode, not one alert per tick ----------
# The 'backend-down' branch repairs nothing by design (restarting TBXark while
# sk-agent is down would skip the backend again), so its per-tick alert only
# repeated the same line every 2 min for as long as the outage lasted. Decision
# ai-01 (24/11): (a) ONE [DEGRADED] escalation per episode, opened when >= 3
# backend-down / real-call failures fall inside a 2 h SLIDING window, closed by
# [REPAIRED] after two healthy real calls more than 5 min apart; (c) the hourly
# health report reads the same state file, so no GREEN while the window holds a
# failure. (b) is REJECTED: no automatic restart of the sk-agent container.
#
# Why a sliding window and not the #4197 consecutive counter: the observed
# signature is FLAPPING (real call times out while initialize answers 401 in
# ~5 ms). A consecutive-failure counter is reset by every healthy tick, so a
# fail/OK/fail/OK/fail pattern never reaches 3 and the episode stays invisible.
# The window lives in its OWN state file, skagent-window-state.json: the check
# rewrites skagent-realcall-state.json wholesale on every failing tick and on
# every repair, so sharing that file would erase the window before each read.
$SkAgentWindowMinutes = 120
$SkAgentWindowThreshold = 3
$SkAgentRepairMinGapMinutes = 5
# One declaration per tick, and only if it fits. Worst case for one note: two
# routes x (initialize + optional initialized notification + tools/call) x 8 s
# = 48 s; the summary's own note follows. The rest of the queue waits.
$SkAgentPublishReserveSec = 60

function Get-SkAgentUtcInstant {
    # Every instant in the window state file is a UTC STRING ('yyyy-MM-ddTHH:mm:ssZ').
    # On PS 5.1 ConvertTo-Json turns a [datetime] into the .NET \/Date(...)\/ form
    # and ConvertFrom-Json turns it back into a DateTime, so a value stored as a
    # DateTime comes back with a different type on the other engine — and
    # [datetime]'…Z' converts to LOCAL on both (measured 24/11, 5.1 and 7.6):
    # '09:10Z' becomes '10:10 local', so every stored hour would drift one hour.
    # Parsing with RoundtripKind is the only form that keeps an absolute instant
    # identical on both engines, so it is used for every read.
    param([Parameter(Mandatory)][object]$Value)
    if ($Value -is [datetime]) { return $Value.ToUniversalTime() }
    return [datetime]::Parse("$Value", [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::RoundtripKind).ToUniversalTime()
}

function ConvertTo-SkAgentUtcText {
    param([Parameter(Mandatory)][object]$Value)
    (Get-SkAgentUtcInstant $Value).ToString('yyyy-MM-ddTHH:mm:ssZ')
}

function Update-SkAgentFailureWindow {
    # Records one tick's real-call verdict and maintains the episode state.
    # $Kind is the Invoke-SkAgentRouteCheck verdict. Verdicts are classified by
    # the DECISION ("backend-down OR real-call failures"), not by 'an alert used
    # to be emitted here': what arms the window is "the route is not usable",
    # whether the repair that could follow it is allowed to run yet or not. So
    # realcall-failing, still-failing and its route twin still-missing are the
    # observed failures; cooldown, deferred and unverified are those failures
    # with the repair or its verification postponed; backend-down is the case
    # where the backend itself does not answer. 'dry-run' is NOT a failure: the
    # repair was deliberately not attempted. 'not-404' (initialize answers, but
    # not with 200/404) proves nothing about the real call, and 'recovered' is
    # neutral (verified with initialize on the 404 branch, and the real-call
    # branch re-probes on the next tick anyway): neither arms nor closes.
    # 'skipped'/'disabled' are ticks where no real call ran at all.
    # An OK tick inside an open episode neither resets the failure window nor
    # closes it before two healthy calls more than 5 min apart.
    #
    # Own state file ($skAgentWindowStateFile), NOT the #4197 counter's: the
    # check rewrites skagent-realcall-state.json wholesale on EVERY failing tick
    # ({consecutiveFailures, lastOkLogAt} only) and on every repair, so a window
    # kept there would be erased before each read. An integration test drives the
    # REAL check with this function to pin that. There are no #4197 fields here
    # at all: this file is the window's, that one is the counter's.
    #
    # Publishing is best-effort, ONE attempt per tick (one note can cost up to
    # ~48 s of routes inside a 290 s run budget): a failed publish leaves the
    # declaration at the head of pendingPosts, retried next tick with the same
    # messageId. The state file is what the hourly health report reads, so a red
    # window is reported even while its declaration could not be posted.
    param(
        [Parameter(Mandatory)][ValidateSet('disabled','skipped','ok','not-404','backend-down','realcall-failing','cooldown','deferred','dry-run','recovered','still-missing','still-failing','unverified')]
        [string]$Kind,
        [datetime]$At = (Get-Date).ToUniversalTime()
    )
    # All instants are UTC on disk: the episode id is built from the opening UTC
    # instant, and the repair's scope names that id (an id naming a naive local
    # hour would close another episode, or none). On PS 5.1 a parsed ISO string
    # stays a string and [datetime]$x makes it local; the explicit UTC conversion
    # keeps the two engines identical.
    $At = $At.ToUniversalTime()
    $state = [ordered]@{
        schema               = 2
        windowFailures       = @()
        escalationOpen       = $false
        escalationId         = $null
        escalationOpenedAt   = $null
        pendingPosts         = @()
        firstHealthyAt       = $null
        windowMinutes        = $SkAgentWindowMinutes
        lastWindowKind       = $Kind
        lastWindowAt         = ConvertTo-SkAgentUtcText $At
    }
    if (Test-Path $skAgentWindowStateFile) {
        try {
            $prev = Get-Content $skAgentWindowStateFile -Raw | ConvertFrom-Json
            foreach ($k in @($state.Keys)) {
                if ($prev.PSObject.Properties[$k] -and $null -ne $prev.$k) { $state[$k] = $prev.$k }
            }
        } catch { }
    }
    # Normalise what the file may have held: @() keeps a queue ordered on both
    # engines (measured 24/11 on 5.1 and 7.6: a 1-element JSON array stays an
    # Object[] on both; only a JSON null yields a 1-element @($null), which the
    # Where-Object guard drops).
    $state.pendingPosts = @(@($state.pendingPosts) | Where-Object { $_ -and $_.Text })
    $state.windowFailures = @(@($state.windowFailures) | Where-Object { $_ })

    # ---- 1. fold this tick into the episode (nothing written, nothing posted yet) ----
    $isFailure = $Kind -in @('backend-down', 'realcall-failing', 'cooldown', 'deferred', 'still-failing', 'still-missing', 'unverified')
    $isHealthy = $Kind -eq 'ok'
    $verdict = 'watching'
    $closedEpisodeId = $null

    if ($isHealthy) {
        $prevHealthy = $null
        # Anchor the repair sequence on the FIRST healthy tick, never on the
        # previous one: lastHealthyAt would move to $At on every healthy tick,
        # so two consecutive ticks ~2 min apart would NEVER be > 5 min apart and
        # the escalation would stay open forever. A failure resets the anchor,
        # so the two healthy calls that close must both come after the last
        # failure — an OK tick does NOT reset the failure window, but a failure
        # does restart the repair sequence.
        if ($state.firstHealthyAt) { $prevHealthy = Get-SkAgentUtcInstant $state.firstHealthyAt }
        else { $state.firstHealthyAt = ConvertTo-SkAgentUtcText $At }
        $verdict = 'ok'
        if ($state.escalationOpen) {
            if ($prevHealthy -and (($At - $prevHealthy).TotalMinutes -gt $SkAgentRepairMinGapMinutes)) {
                $gapMin = [math]::Round(($At - $prevHealthy).TotalMinutes, 0)
                # Scope by the OPEN's POSTING HOUR ('HH:MMZ'), and keep the
                # messageId in the same marker line as the human-readable name.
                # The organ matches a scoped close on three forms only: the
                # escalation's messageId, an issue ref present in its body, or
                # its posting hour (repair_names, #4746). Reported by ai-01 on
                # 24/11: a messageId-scoped close STOPS closing after the
                # dashboard is condensed, because the archive no longer serves
                # the original [msg: id] (ids are formed at read time) — the
                # escalation rings again as overdue. The posting hour survives
                # condensation (it is the entry's own header), so it is what
                # this close names. #4897 is deliberately NOT in the marker:
                # every escalation on this seat citing that issue would match.
                $closedEpisodeId = "$($state.escalationId)"
                $scopeHour = $null
                $openedSince = $null
                if ($state.escalationOpenedAt) {
                    $openedSince = Get-SkAgentUtcInstant $state.escalationOpenedAt
                    $scopeHour = $openedSince.ToString('HH:mm') + 'Z'
                }
                # Fallback for a legacy state file that opened an episode before
                # escalationOpenedAt existed: the id embeds the opening UTC
                # instant, so the hour is recovered from it instead of degrading
                # to a lane-wide close.
                if (-not $scopeHour -and $closedEpisodeId -match '(\d{8}T\d{6})Z$') {
                    # AssumeUniversal yields a LOCAL DateTime (measured: this
                    # path printed 09:04Z for an 08:04Z open on a UTC+1 seat).
                    # Convert back to UTC before formatting, or the close names
                    # an hour that matches no escalation's posting time.
                    $recovered = [datetime]::ParseExact($Matches[1], 'yyyyMMddTHHmmss', [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::AssumeUniversal)
                    $scopeHour = $recovered.ToUniversalTime().ToString('HH:mm') + 'Z'
                }
                $durationText = ''
                if ($openedSince) { $durationText = " Episode lasted $([int][math]::Round(($At - $openedSince).TotalMinutes)) min." }
                # Distinct stable id, or the server would dedup the REPAIRED
                # against the OPEN (same messageId = same note, #3276).
                $state.pendingPosts = @(@($state.pendingPosts) + @{
                    Level     = 'REPAIRED'
                    EpisodeId = $closedEpisodeId
                    Text      = "[REPAIRED] sk-agent real call healthy twice, $gapMin min apart (> $SkAgentRepairMinGapMinutes).$durationText Episode closed by the watchdog; no sk-agent container restart was performed." + [char]10 + "scope: $scopeHour $closedEpisodeId" + [char]10 + "id: $closedEpisodeId-repaired"
                })
                $state.escalationOpen = $false
                $state.escalationId = $null
                $state.escalationOpenedAt = $null
                $state.windowFailures = @()
                $state.firstHealthyAt = $null
                $verdict = 'repaired'
            } else {
                $verdict = 'ok-one-healthy-call'
            }
        }
    } elseif ($isFailure) {
        $state.firstHealthyAt = $null
        $state.windowFailures = @(@($state.windowFailures) + @((ConvertTo-SkAgentUtcText $At)))
    }
    # The remaining kinds neither arm the window nor count as health:
    # firstHealthyAt is left untouched, so a dry-run or a skipped tick does not
    # fake the two healthy calls a close requires — but it does not restart the
    # sequence either, since no real call contradicts the previous healthy one.

    $cut = $At.AddMinutes(-$SkAgentWindowMinutes)
    $state.windowFailures = @(@($state.windowFailures) | Where-Object { (Get-SkAgentUtcInstant $_) -ge $cut })

    if (-not $state.escalationOpen -and @($state.windowFailures).Count -ge $SkAgentWindowThreshold) {
        $state.escalationOpen = $true
        $state.escalationId = 'watchdog-skagent-4897-' + $env:COMPUTERNAME.ToLower() + '-' + $At.ToString('yyyyMMddTHHmmssZ')
        $state.escalationOpenedAt = ConvertTo-SkAgentUtcText $At
        $n = @($state.windowFailures).Count
        $state.pendingPosts = @(@($state.pendingPosts) + @{
            Level     = 'DEGRADED'
            EpisodeId = $state.escalationId
            # No issue ref in this body on purpose: the organ matches a scoped
            # close on an issue ref present in the OPEN body, so '#4897' here
            # would let an unrelated scoped close on this seat close this
            # escalation. The id already carries the number inside its own name
            # (watchdog-skagent-4897-*), which the organ never reads as a ref.
            Text      = "[DEGRADED] sk-agent real call failing: $n backend-down / real-call failure(s) inside ${SkAgentWindowMinutes} min (flapping tolerated: an OK tick does not reset this window). No automatic restart of the sk-agent container by this watchdog (decision b rejected); this escalation replaces the per-tick alert. It is closed after two healthy real calls more than $SkAgentRepairMinGapMinutes min apart." + [char]10 + "id: $($state.escalationId)"
        })
        $verdict = 'degraded-open'
    } elseif ($state.escalationOpen -and $isFailure) {
        $verdict = 'degraded-open-already'
    }
    # The queue is ordered and a NEW declaration is APPENDED, never overwriting
    # an unposted one: if the close of episode 1 could not be posted and episode
    # 2 opens before the dashboard is back, both are owed, in order. A single
    # pendingPost slot would have dropped the open of episode 2, and its later
    # close would be a [REPAIRED] naming an escalation nobody could read.
    # A close drops the unposted OPEN OF THE SAME EPISODE (matched on the
    # episodeId each declaration carries, never on the text): an episode that was
    # never declared needs no close to erase it, and posting its open now would
    # report a stale outage as a new one. Its close is dropped too in that case —
    # a [REPAIRED] whose open never reached the dashboard would close an
    # escalation nobody ever read. A close whose open WAS posted is still owed.
    # Every other declaration survives, including the open of an episode that
    # started while the dashboard was down.
    if ($verdict -eq 'repaired' -and $closedEpisodeId) {
        $openOwed = @(@($state.pendingPosts) | Where-Object {
            $_.Level -eq 'DEGRADED' -and $_.EpisodeId -eq $closedEpisodeId
        }).Count -gt 0
        $state.pendingPosts = @(@($state.pendingPosts) | Where-Object {
            if ($_.Level -eq 'DEGRADED' -and $_.EpisodeId -eq $closedEpisodeId) { return $false }
            if ($openOwed -and $_.Level -eq 'REPAIRED' -and $_.EpisodeId -eq $closedEpisodeId) { return $false }
            return $true
        })
    }
    $state.lastWindowKind = $Kind
    $state.lastWindowAt = ConvertTo-SkAgentUtcText $At

    # ---- 2. persist FIRST ----
    # Written before any post on purpose. A run cut after this line leaves every
    # declaration owed: the next tick posts them with the same messageId. A run
    # cut after a post leaves it owed too, and the server dedups the second
    # attempt (messageId is an idempotency key, #3276). Both orders converge.
    $json = $state | ConvertTo-Json -Depth 5
    [System.IO.File]::WriteAllText($skAgentWindowStateFile, $json, (New-Object System.Text.UTF8Encoding($false)))

    # ---- 3. publish the head of the queue, best-effort, then acknowledge ----
    # ONE attempt per tick, not a drain: a fleet note costs up to two 8 s routes
    # plus its initialize calls, and this runs inside the 290 s budget AFTER the
    # probe and any repair. Draining a backlog here is what would get the next
    # run killed mid-tick. The rest of the queue waits for the following ticks
    # (the task fires every 2 min), in order, so a close never outruns its open.
    $pending = @($state.pendingPosts)
    if ($pending.Count -gt 0) {
        $head = $pending[0]
        if ((Get-RunSecondsLeft) -lt $SkAgentPublishReserveSec) {
            Write-Log 'WARN' "sk-agent $($head.Level) still queued: $([int](Get-RunSecondsLeft))s left before the task's time limit, less than the ${SkAgentPublishReserveSec}s a fleet note may need. The next tick retries it with the same messageId."
            if ($verdict -eq 'watching') { $verdict = 'pending-post-retry' }
            elseif ($verdict -eq 'degraded-open') { $verdict = 'degraded-open-unposted' }
            elseif ($verdict -eq 'repaired') { $verdict = 'repaired-unposted' }
        } elseif (Publish-FleetNote -Level $head.Level -Type 'workspace' -Text $head.Text) {
            if ($head.Level -eq 'DEGRADED') {
                Write-Log 'ALERT' "sk-agent episode OPEN: [DEGRADED] posted (id $($head.EpisodeId))."
            } else {
                Write-Log 'OK' "sk-agent episode CLOSED: two healthy real calls more than $SkAgentRepairMinGapMinutes min apart, [REPAIRED] posted."
            }
            $state.pendingPosts = @($pending | Select-Object -Skip 1)
            $json = $state | ConvertTo-Json -Depth 5
            [System.IO.File]::WriteAllText($skAgentWindowStateFile, $json, (New-Object System.Text.UTF8Encoding($false)))
        } else {
            Write-Log 'WARN' "sk-agent $($head.Level) NOT posted (dashboard unreachable) — it stays at the head of pendingPosts and the next tick retries it with the same messageId."
            if ($verdict -eq 'watching') { $verdict = 'pending-post-retry' }
            elseif ($verdict -eq 'degraded-open') { $verdict = 'degraded-open-unposted' }
            elseif ($verdict -eq 'repaired') { $verdict = 'repaired-unposted' }
        }
    }
    return $verdict
}

function Invoke-SkAgentRouteCheck {
    # Returns one verdict: 'disabled', 'skipped', 'ok', 'not-404',
    # 'backend-down', 'realcall-failing', 'cooldown', 'deferred', 'dry-run',
    # 'recovered', 'still-missing', 'still-failing', 'unverified'. Reads
    # $lastRouteRepairAt, $routeRepairStateFile, $RouteRepairCooldownMin and
    # $RouteRepairWorstCaseSec, which main defines for 3b, plus
    # $skAgentRealCallFailures, $skAgentRealCallLastOkLogAt and
    # $skAgentRealCallStateFile (its own consecutive-failure state, #4197).
    if ([string]::IsNullOrEmpty($SkAgentRouteUrl) -or [string]::IsNullOrEmpty($SkAgentBackendUrl)) { return 'disabled' }
    # TBXark already restarted in this run: it is registering its backends
    # right now, and the next tick re-reads the route.
    if (@($script:repairs | Where-Object { "$_" -like 'tbxark-restart*' }).Count -gt 0) { return 'skipped' }
    if ((Get-RunSecondsLeft) -lt (4 * $SkAgentProbeTimeoutSec + 10)) {
        Write-Log 'WARN' "sk-agent route check skipped: $([int](Get-RunSecondsLeft))s left before the task's time limit."
        return 'skipped'
    }
    $routeStatus = Get-McpInitializeStatus -Url $SkAgentRouteUrl -Bearer $bearer -TimeoutSec $SkAgentProbeTimeoutSec
    if ($routeStatus -eq 200) {
        # #4197: initialize 200 proves nothing on this route. On 11-12/10 the
        # proxy served initialize 200 from its cached session for 12 h while
        # every session-bound call failed behind it. The real call below is
        # the probe; initialize stays as the cheap 404/not-404 gate.
        $real = Invoke-SkAgentRouteRealCall -Url $SkAgentRouteUrl -Bearer $bearer -TimeoutSec $SkAgentProbeTimeoutSec
        if ($real.Ok) {
            $changed = $false
            $okLogAt = $skAgentRealCallLastOkLogAt.ToString('o')
            if ([int]$skAgentRealCallFailures -gt 0) { $changed = $true }
            if (((Get-Date) - $skAgentRealCallLastOkLogAt).TotalMinutes -ge $SkAgentOkLogPeriodMin) {
                Write-Log 'OK' "sk-agent route real call healthy (initialize + tools/call list_agents)"
                $okLogAt = (Get-Date).ToString('o')
                $changed = $true
            }
            if ($changed) {
                @{ consecutiveFailures = 0; lastOkLogAt = $okLogAt } | ConvertTo-Json |
                    Set-Content -Path $skAgentRealCallStateFile -Encoding utf8
            }
            return 'ok'
        }
        # Persisted BEFORE any decision: a run cut mid-outage must keep the
        # count — three of these ticks are what arm the repair.
        $failures = [int]$skAgentRealCallFailures + 1
        @{ consecutiveFailures = $failures; lastOkLogAt = $skAgentRealCallLastOkLogAt.ToString('o') } | ConvertTo-Json |
            Set-Content -Path $skAgentRealCallStateFile -Encoding utf8
        $backendStatus = Get-McpInitializeStatus -Url $SkAgentBackendUrl -TimeoutSec $SkAgentProbeTimeoutSec
        if ($backendStatus -notin @(200, 401)) {
            Write-Log 'WARN' "sk-agent route answered initialize 200 but the real call fails ($($real.Detail)) and sk-agent does not answer on its own port either (HTTP $backendStatus) — NOT restarting TBXark, it would skip the backend again. The #4897 window below carries the escalation."
            return 'backend-down'
        }
        if ($failures -lt $SkAgentRealCallFailThreshold) {
            Write-Log 'WARN' "sk-agent route answered initialize 200 but the real call fails ($($real.Detail)) — failure $failures/$SkAgentRealCallFailThreshold, sk-agent answers on its own port (HTTP $backendStatus), waiting for the next tick."
            return 'realcall-failing'
        }
        $minutesSinceRouteRepair = ((Get-Date) - $lastRouteRepairAt).TotalMinutes
        if ($minutesSinceRouteRepair -lt $RouteRepairCooldownMin) {
            Write-Log 'WARN' "sk-agent route answered initialize 200 but the real call has failed $failures ticks in a row while sk-agent answers, but TBXark was restarted $([math]::Round($minutesSinceRouteRepair,0)) min ago (< $RouteRepairCooldownMin) — waiting, not restarting"
            $script:alerts += 'skagent-realcall-failing-restart-on-cooldown'
            return 'cooldown'
        }
        if ((Get-RunSecondsLeft) -lt $RouteRepairWorstCaseSec) {
            Write-Log 'WARN' "sk-agent route answered initialize 200 but the real call has failed $failures ticks in a row while sk-agent answers, but a TBXark restart needs ${RouteRepairWorstCaseSec}s and $([int](Get-RunSecondsLeft))s are left before the task's time limit — deferring to the next tick."
            $script:alerts += 'skagent-realcall-failing-restart-deferred: not enough run time left'
            return 'deferred'
        }
        Write-Log 'WARN' "sk-agent route answered initialize 200 for $failures consecutive ticks while the real call fails ($($real.Detail)) and sk-agent answers on its own port (HTTP $backendStatus) — restarting TBXark alone."
        if ($Mode -eq 'dry-run') {
            Write-Log 'INFO' 'DRY-RUN: would docker restart myia-mcp-proxy (TBXark only, sk-agent real call)'
            return 'dry-run'
        }
        & docker restart myia-mcp-proxy 2>&1 | Out-Null
        $script:repairs += 'tbxark-restart(skagent-real-call-failing)'
        # Written before the wait, as in 3b: a run cut by the task limit must
        # still arm the shared cooldown.
        @{ lastRouteRepairAt = (Get-Date).ToString('o') } | ConvertTo-Json | Set-Content -Path $routeRepairStateFile -Encoding utf8
        # The repair consumed the failure count: reset it so the cooldown
        # window that follows does not re-fire on the first re-failing tick.
        @{ consecutiveFailures = 0; lastOkLogAt = $skAgentRealCallLastOkLogAt.ToString('o') } | ConvertTo-Json |
            Set-Content -Path $skAgentRealCallStateFile -Encoding utf8
        # Verified on the REAL call — an initialize-200 verify would confirm
        # nothing here, it is exactly the signal that stayed green for 12 h.
        $sw = [System.Diagnostics.Stopwatch]::StartNew()
        while ($true) {
            if ((Get-RunSecondsLeft) -lt ($SkAgentProbeTimeoutSec + 10)) {
                $script:deferredVerifications += 'skagent-realcall-repair-unverified: run budget ended before the real call answered — next tick re-probes (repair recorded)'
                Write-Log 'WARN' "TBXark-only restart done for the real-call route, which has not answered yet — verdict deferred to the next tick."
                return 'unverified'
            }
            $after = Invoke-SkAgentRouteRealCall -Url $SkAgentRouteUrl -Bearer $bearer -TimeoutSec $SkAgentProbeTimeoutSec
            if ($after.Ok) {
                Write-Log 'OK' "sk-agent route real call back after a TBXark-only restart ($([int]$sw.Elapsed.TotalSeconds)s)"
                return 'recovered'
            }
            if ($sw.Elapsed.TotalSeconds -ge $SkAgentVerifyCapSec) { break }
            Start-Sleep -Seconds $SkAgentVerifyIntervalSec
        }
        Write-Log 'ERROR' "sk-agent route real call STILL FAILING after TBXark-only restart (initialize $($after.InitStatus), tools/call $($after.CallStatus))"
        $script:alerts += "skagent-realcall-still-failing-after-tbxark-restart: init-$($after.InitStatus)-call-$($after.CallStatus)"
        return 'still-failing'
    }
    if ($routeStatus -ne 404) {
        Write-Log 'WARN' "sk-agent route through TBXark answered HTTP $routeStatus — not a missing route, nothing to repair here."
        return 'not-404'
    }
    $backendStatus = Get-McpInitializeStatus -Url $SkAgentBackendUrl -TimeoutSec $SkAgentProbeTimeoutSec
    if ($backendStatus -notin @(200, 401)) {
        Write-Log 'WARN' "TBXark has no sk-agent route (HTTP 404) and sk-agent does not answer on its own port either (HTTP $backendStatus) — NOT restarting TBXark, it would skip the backend again. The #4897 window below carries the escalation."
        return 'backend-down'
    }
    $minutesSinceRouteRepair = ((Get-Date) - $lastRouteRepairAt).TotalMinutes
    if ($minutesSinceRouteRepair -lt $RouteRepairCooldownMin) {
        Write-Log 'WARN' "TBXark has no sk-agent route (HTTP 404) although sk-agent answers, but TBXark was restarted $([math]::Round($minutesSinceRouteRepair,0)) min ago (< $RouteRepairCooldownMin) — waiting, not restarting"
        $script:alerts += 'skagent-route-missing-restart-on-cooldown'
        return 'cooldown'
    }
    if ((Get-RunSecondsLeft) -lt $RouteRepairWorstCaseSec) {
        Write-Log 'WARN' "TBXark has no sk-agent route (HTTP 404) although sk-agent answers, but a TBXark restart needs ${RouteRepairWorstCaseSec}s and $([int](Get-RunSecondsLeft))s are left before the task's time limit — deferring to the next tick."
        $script:alerts += 'skagent-route-missing-restart-deferred: not enough run time left'
        return 'deferred'
    }
    Write-Log 'WARN' "TBXark has no sk-agent route (HTTP 404) while sk-agent answers on its own port (HTTP $backendStatus) — restarting TBXark alone."
    if ($Mode -eq 'dry-run') {
        Write-Log 'INFO' 'DRY-RUN: would docker restart myia-mcp-proxy (TBXark only, sk-agent route)'
        return 'dry-run'
    }
    & docker restart myia-mcp-proxy 2>&1 | Out-Null
    $script:repairs += 'tbxark-restart(skagent-route-missing)'
    # Written before the wait, as in 3b: a run cut by the task limit must still
    # arm the shared cooldown.
    @{ lastRouteRepairAt = (Get-Date).ToString('o') } | ConvertTo-Json | Set-Content -Path $routeRepairStateFile -Encoding utf8
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $after = $null
    while ($true) {
        if ((Get-RunSecondsLeft) -lt ($SkAgentProbeTimeoutSec + 10)) {
            $script:deferredVerifications += 'skagent-route-repair-unverified: run budget ended before the route answered — next tick re-probes (repair recorded)'
            Write-Log 'WARN' "TBXark-only restart done for the sk-agent route, which has not answered yet$(if ($null -ne $after) { " (last probe HTTP $after)" }) — verdict deferred to the next tick."
            return 'unverified'
        }
        # 0 while TBXark restarts, 404 until it has registered sk-agent.
        $after = Get-McpInitializeStatus -Url $SkAgentRouteUrl -Bearer $bearer -TimeoutSec $SkAgentProbeTimeoutSec
        if ($after -notin @(0, 404)) {
            Write-Log 'OK' "sk-agent route back through TBXark after a TBXark-only restart (HTTP $after, $([int]$sw.Elapsed.TotalSeconds)s)"
            return 'recovered'
        }
        if ($sw.Elapsed.TotalSeconds -ge $SkAgentVerifyCapSec) { break }
        Start-Sleep -Seconds $SkAgentVerifyIntervalSec
    }
    Write-Log 'ERROR' "sk-agent route STILL MISSING after TBXark-only restart (HTTP $after)"
    $script:alerts += "skagent-route-still-missing-after-tbxark-restart: http-$after"
    return 'still-missing'
}

# ---------- tool lists: relay vs backend (3e, #5757) ----------
# TBXark reads each backend's tool list once, at its own start, and serves that
# copy until it restarts. A backend replaced since then is served with its old
# names and parameters: on 25/12 roosync_dashboard had 25 parameters through the
# relay and 27 on the host, and after the sk-agent container was replaced the
# relay served 9 tools instead of 14. No probe above sees that: the old tools
# still answer. A dead session behind a matching list is 3d's real call.
$ToolListRoutes = @('roo-state-manager', 'sk-agent')
$ToolListTimeoutSec = 10
# Two runs in a row (2 min apart) before a restart, which drops every session.
$ToolListMismatchThreshold = 2
$ToolListVerifyCapSec = 60
$ToolListVerifyIntervalSec = 5

function Get-RelayBackends {
    # The relay's own config says which backend stands behind each route and
    # with what headers. Read from the running container unless a file is given.
    # The text holds tokens: nothing of it is ever logged but the URL.
    param([string]$ConfigFile)
    try {
        if ($ConfigFile) { $text = Get-Content -Path $ConfigFile -Raw -Encoding utf8 -ErrorAction Stop }
        else { $text = (& docker exec myia-mcp-proxy cat /config/config.json 2>$null) -join "`n" }
        $config = $text | ConvertFrom-Json -ErrorAction Stop
    } catch { return $null }
    if (-not $config.mcpServers) { return $null }
    $backends = @{}
    foreach ($server in $config.mcpServers.PSObject.Properties) {
        if (-not $server.Value.url) { continue }   # stdio child of the relay
        $headers = @{}
        if ($server.Value.headers) {
            foreach ($h in $server.Value.headers.PSObject.Properties) { $headers[$h.Name] = "$($h.Value)" }
        }
        $filter = $server.Value.options.toolFilter
        if (-not $filter) { $filter = $config.mcpProxy.options.toolFilter }
        $backends[$server.Name] = @{
            # The container reaches the Windows host under a name of its own;
            # from here the same service is on the loopback.
            Url     = "$($server.Value.url)" -replace '//host\.docker\.internal(?=[:/])', '//127.0.0.1'
            Headers = $headers
            Filter  = $filter
        }
    }
    return $backends
}

function Get-McpToolList {
    # initialize -> notifications/initialized -> tools/list, every page.
    # Returns @{ Ok; Tools; Detail }.
    param([Parameter(Mandatory)][string]$Url, [hashtable]$Headers = @{}, [int]$TimeoutSec = 10)
    $sent = @{ 'Content-Type' = 'application/json'; 'Accept' = 'application/json, text/event-stream' }
    foreach ($k in $Headers.Keys) { $sent[$k] = $Headers[$k] }
    $initBody = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"mcp-watchdog-toollist","version":"1"}}}'
    try {
        $init = Invoke-WebRequest -Uri $Url -Method Post -Headers $sent -Body $initBody `
                                  -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop
        foreach ($k in @($init.Headers.Keys)) { if ("$k" -ieq 'mcp-session-id') { $sent['mcp-session-id'] = "$($init.Headers[$k])"; break } }
        $null = Invoke-WebRequest -Uri $Url -Method Post -Headers $sent -Body '{"jsonrpc":"2.0","method":"notifications/initialized"}' `
                                  -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction SilentlyContinue
        $tools = @()
        $cursor = $null
        for ($page = 1; $page -le 10; $page++) {
            $request = @{ jsonrpc = '2.0'; id = $page + 1; method = 'tools/list'; params = @{} }
            if ($cursor) { $request.params.cursor = $cursor }
            $resp = Invoke-WebRequest -Uri $Url -Method Post -Headers $sent -Body ($request | ConvertTo-Json -Compress) `
                                      -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop
            # Decoded as UTF-8 here: PS 5.1 reads a reply without charset as
            # Latin-1, and the two sides may not declare the same one.
            $text = if ($resp.RawContentStream) { [System.Text.Encoding]::UTF8.GetString($resp.RawContentStream.ToArray()) } else { "$($resp.Content)" }
            $payloads = if ($text -match '(?m)^data:') {
                @($text -split "\r?\n" | Where-Object { $_ -match '^data:' } | ForEach-Object { $_ -replace '^data:\s*', '' })
            } else { @($text) }
            $result = $null
            foreach ($payload in $payloads) {
                try { $message = $payload | ConvertFrom-Json -ErrorAction Stop } catch { continue }
                if ($message -and $message.PSObject.Properties['result']) { $result = $message.result }
            }
            if (-not $result -or -not $result.PSObject.Properties['tools']) {
                return @{ Ok = $false; Tools = @(); Detail = 'tools/list returned no tool list' }
            }
            $tools += @($result.tools)
            $cursor = $result.nextCursor
            if (-not $cursor) { return @{ Ok = $true; Tools = $tools; Detail = '' } }
        }
        return @{ Ok = $false; Tools = @(); Detail = 'tools/list did not end after 10 pages' }
    } catch {
        return @{ Ok = $false; Tools = @(); Detail = "$($_.Exception.Message)" }
    }
}

function ConvertTo-SchemaText {
    # One JSON Schema node as canonical text: keys sorted, annotations dropped,
    # so two texts differ only when the parameter itself does. -NameMap marks a
    # map whose keys are names (a parameter called 'description' is kept).
    param($Node, [switch]$NameMap)
    if ($Node -is [System.Management.Automation.PSCustomObject]) {
        $parts = foreach ($name in @($Node.PSObject.Properties | ForEach-Object { $_.Name } | Sort-Object -CaseSensitive)) {
            if (-not $NameMap -and $name -cin @('description', 'title', 'examples', '$schema', '$comment')) { continue }
            $value = $Node.$name
            if (-not $NameMap -and $name -cin @('required', 'enum') -and $value -is [array]) { $value = @($value | Sort-Object -CaseSensitive) }
            $isMap = (-not $NameMap) -and ($name -cin @('properties', 'patternProperties', '$defs', 'definitions'))
            "${name}:$(ConvertTo-SchemaText -Node $value -NameMap:$isMap)"
        }
        return '{' + (@($parts) -join ',') + '}'
    }
    if ($Node -is [array]) { return '[' + (@(foreach ($item in $Node) { ConvertTo-SchemaText -Node $item }) -join ',') + ']' }
    return (ConvertTo-Json -InputObject $Node -Compress)
}

function Get-ToolListDifference {
    # Names what differs between the backend's tools and the relay's copy.
    # Empty string = same tools, same parameters. Only inputSchema.properties
    # and .required are compared: the relay re-serialises the rest.
    param([object[]]$BackendTools, [object[]]$RelayTools)
    $backend = New-Object System.Collections.Hashtable ([System.StringComparer]::Ordinal)
    foreach ($t in $BackendTools) { $backend[$t.name] = $t }
    $relayed = New-Object System.Collections.Hashtable ([System.StringComparer]::Ordinal)
    foreach ($t in $RelayTools) { $relayed[$t.name] = $t }
    $out = @()
    $missing = @($backend.Keys | Where-Object { -not $relayed.ContainsKey($_) } | Sort-Object)
    $extra = @($relayed.Keys | Where-Object { -not $backend.ContainsKey($_) } | Sort-Object)
    if ($missing) { $out += "tools missing on relay: $($missing -join ', ')" }
    if ($extra) { $out += "tools only on relay: $($extra -join ', ')" }
    foreach ($tool in @($backend.Keys | Where-Object { $relayed.ContainsKey($_) } | Sort-Object)) {
        $b = $backend[$tool].inputSchema
        $r = $relayed[$tool].inputSchema
        $bNames = @($b.properties.PSObject.Properties | ForEach-Object { $_.Name } | Where-Object { $_ } | Sort-Object)
        $rNames = @($r.properties.PSObject.Properties | ForEach-Object { $_.Name } | Where-Object { $_ } | Sort-Object)
        $parts = @()
        $gone = @($bNames | Where-Object { $rNames -cnotcontains $_ })
        $stale = @($rNames | Where-Object { $bNames -cnotcontains $_ })
        $changed = @($bNames | Where-Object {
            $rNames -ccontains $_ -and (ConvertTo-SchemaText -Node $b.properties.$_) -cne (ConvertTo-SchemaText -Node $r.properties.$_)
        })
        if ($gone) { $parts += "parameters missing on relay: $($gone -join ', ')" }
        if ($stale) { $parts += "parameters only on relay: $($stale -join ', ')" }
        if ($changed) { $parts += "parameters changed: $($changed -join ', ')" }
        $bRequired = @($b.required | Where-Object { $_ } | Sort-Object) -join ','
        $rRequired = @($r.required | Where-Object { $_ } | Sort-Object) -join ','
        if ($bRequired -cne $rRequired) { $parts += "required [$rRequired] on relay, [$bRequired] on backend" }
        if ($parts) { $out += "$tool ($($parts -join '; '))" }
    }
    return ($out -join ' | ')
}

function Compare-RouteToolList {
    # Returns @{ Ok; Difference; Detail; Count }. Ok = $false means one side
    # could not be read: no verdict, and no restart on it.
    param([string]$Route, [hashtable]$Backend)
    $fail = { param($Why) @{ Ok = $false; Difference = ''; Detail = $Why; Count = 0 } }
    $onBackend = Get-McpToolList -Url $Backend.Url -Headers $Backend.Headers -TimeoutSec $ToolListTimeoutSec
    if (-not $onBackend.Ok) { return (& $fail "backend $($Backend.Url): $($onBackend.Detail)") }
    # A backend still starting may list nothing: not a list to restart towards.
    if (@($onBackend.Tools).Count -eq 0) { return (& $fail "backend $($Backend.Url) lists no tool") }
    $onRelay = Get-McpToolList -Url "$RelayBaseUrl/$Route/mcp" -Headers @{ Authorization = "Bearer $bearer" } -TimeoutSec $ToolListTimeoutSec
    if (-not $onRelay.Ok) { return (& $fail "relay route /$Route/mcp: $($onRelay.Detail)") }
    $visible = @($onBackend.Tools)
    if ($Backend.Filter -and $Backend.Filter.list) {
        if ("$($Backend.Filter.mode)" -ieq 'block') { $visible = @($visible | Where-Object { @($Backend.Filter.list) -cnotcontains $_.name }) }
        elseif ("$($Backend.Filter.mode)" -ieq 'allow') { $visible = @($visible | Where-Object { @($Backend.Filter.list) -ccontains $_.name }) }
    }
    $difference = Get-ToolListDifference -BackendTools $visible -RelayTools @($onRelay.Tools)
    return @{ Ok = $true; Difference = $difference; Detail = "relay $(@($onRelay.Tools).Count) tools, backend $($visible.Count)"; Count = $visible.Count }
}

function Invoke-ToolListGuard {
    # Returns one 'route=verdict' per route: match, differs, persistent,
    # cooldown, deferred, dry-run, recovered, still-differs, unverified,
    # unreadable, skipped, not-relayed. Reads $lastRouteRepairAt,
    # $routeRepairStateFile, $RouteRepairCooldownMin, $RouteRepairWorstCaseSec
    # (3b) and $toolListStateFile.
    if (-not $RelayBaseUrl) { return @() }
    # TBXark restarted earlier in this run: it is re-reading its backends now.
    if (@($script:repairs | Where-Object { "$_" -like 'tbxark-restart*' }).Count -gt 0) { return @('skipped(relay restarted in this run)') }
    $backends = Get-RelayBackends -ConfigFile $RelayConfigFile
    if ($null -eq $backends) {
        Write-Log 'WARN' 'tool-list guard: relay config not readable (docker exec myia-mcp-proxy, or -RelayConfigFile) — nothing compared.'
        return @('unreadable')
    }

    $state = @{}
    foreach ($route in $ToolListRoutes) { $state[$route] = @{ mismatches = 0; restartedFor = ''; alerted = $false } }
    if (Test-Path $toolListStateFile) {
        try {
            $saved = Get-Content $toolListStateFile -Raw | ConvertFrom-Json
            foreach ($route in $ToolListRoutes) {
                $s = $saved.$route
                if ($s) { $state[$route] = @{ mismatches = [int]$s.mismatches; restartedFor = "$($s.restartedFor)"; alerted = [bool]$s.alerted } }
            }
        } catch { }
    }

    $verdicts = [ordered]@{}
    $toRestart = [ordered]@{}   # route -> difference
    foreach ($route in $ToolListRoutes) {
        if (-not $backends.ContainsKey($route)) { $verdicts[$route] = 'not-relayed'; continue }
        # Worst case: two sides x (initialize + notification + one page).
        if ((Get-RunSecondsLeft) -lt (6 * $ToolListTimeoutSec)) { $verdicts[$route] = 'skipped'; continue }
        $compared = Compare-RouteToolList -Route $route -Backend $backends[$route]
        if (-not $compared.Ok) {
            # Counter left as it is: nothing was compared.
            Write-Log 'WARN' "tool-list guard: $route not compared — $($compared.Detail)"
            $verdicts[$route] = 'unreadable'
            continue
        }
        if (-not $compared.Difference) {
            $state[$route] = @{ mismatches = 0; restartedFor = ''; alerted = $false }
            $verdicts[$route] = "match($($compared.Count))"
            continue
        }
        $state[$route].mismatches += 1
        $shown = $compared.Difference
        if ($shown.Length -gt 800) { $shown = $shown.Substring(0, 800) + ' ...' }
        Write-Log 'WARN' "tool-list guard: $route differs on run $($state[$route].mismatches) ($($compared.Detail)) — $shown"
        if ($state[$route].restartedFor -ceq $compared.Difference) {
            # A restart already failed to remove this exact difference: another
            # one would only drop the sessions again.
            if (-not $state[$route].alerted) {
                $script:alerts += "tool-list-differs-after-restart: $route"
                $state[$route].alerted = $true
            }
            $verdicts[$route] = 'persistent'
        } elseif ($state[$route].mismatches -lt $ToolListMismatchThreshold) {
            $verdicts[$route] = 'differs'
        } else {
            $toRestart[$route] = $compared.Difference
        }
    }

    $saveState = { $state | ConvertTo-Json -Depth 3 | Set-Content -Path $toolListStateFile -Encoding utf8 }

    if ($toRestart.Count -gt 0) {
        $names = @($toRestart.Keys) -join ', '
        $verdict = $null
        $minutesSinceRouteRepair = ((Get-Date) - $lastRouteRepairAt).TotalMinutes
        if ($minutesSinceRouteRepair -lt $RouteRepairCooldownMin) {
            Write-Log 'WARN' "tool-list guard: $names differ, but TBXark was restarted $([math]::Round($minutesSinceRouteRepair,0)) min ago (< $RouteRepairCooldownMin) — waiting, not restarting"
            $verdict = 'cooldown'
        } elseif ((Get-RunSecondsLeft) -lt $RouteRepairWorstCaseSec) {
            Write-Log 'WARN' "tool-list guard: $names differ, not enough run time left for a restart — deferring to the next tick."
            $verdict = 'deferred'
        } elseif ($Mode -eq 'dry-run') {
            Write-Log 'INFO' "DRY-RUN: would docker restart myia-mcp-proxy (TBXark only, tool list differs: $names)"
            $verdict = 'dry-run'
        }
        if ($verdict) {
            foreach ($route in @($toRestart.Keys)) { $verdicts[$route] = $verdict }
        } else {
            Write-Log 'WARN' "tool-list guard: restarting TBXark alone, its tool list is stale for: $names"
            & docker restart myia-mcp-proxy 2>&1 | Out-Null
            $script:repairs += "tbxark-restart(tool-list-differs: $names)"
            # Both written before the wait: a run cut there keeps the cooldown.
            @{ lastRouteRepairAt = (Get-Date).ToString('o') } | ConvertTo-Json | Set-Content -Path $routeRepairStateFile -Encoding utf8
            foreach ($route in @($toRestart.Keys)) {
                $state[$route].mismatches = 0
                $state[$route].restartedFor = $toRestart[$route]
            }
            & $saveState
            $sw = [System.Diagnostics.Stopwatch]::StartNew()
            $pending = @($toRestart.Keys)
            $last = @{}
            while ($pending) {
                if ((Get-RunSecondsLeft) -lt (6 * $ToolListTimeoutSec)) { break }
                Start-Sleep -Seconds $ToolListVerifyIntervalSec
                foreach ($route in $pending) {
                    $last[$route] = Compare-RouteToolList -Route $route -Backend $backends[$route]
                    if ($last[$route].Ok -and -not $last[$route].Difference) {
                        Write-Log 'OK' "tool-list guard: $route lists match again after the restart ($($last[$route].Count) tools)"
                        $state[$route] = @{ mismatches = 0; restartedFor = ''; alerted = $false }
                        $verdicts[$route] = 'recovered'
                        $pending = @($pending | Where-Object { $_ -ne $route })
                    }
                }
                if ($sw.Elapsed.TotalSeconds -ge $ToolListVerifyCapSec) { break }
            }
            foreach ($route in $pending) {
                if ($last[$route] -and $last[$route].Ok) {
                    Write-Log 'ERROR' "tool-list guard: $route STILL differs after the restart — $($last[$route].Difference)"
                    $script:alerts += "tool-list-differs-after-restart: $route"
                    $state[$route].restartedFor = $last[$route].Difference
                    $state[$route].alerted = $true
                    $verdicts[$route] = 'still-differs'
                } else {
                    $script:deferredVerifications += "tool-list-restart-unverified: $route could not be compared before the run ended"
                    $verdicts[$route] = 'unverified'
                }
            }
        }
    }
    & $saveState
    return @($ToolListRoutes | Where-Object { $verdicts.Contains($_) } | ForEach-Object { "$_=$($verdicts[$_])" })
}

# ---------- main ----------
Write-Log 'INFO' "Watchdog start (mode=$Mode, e2e=$e2eUrl)"

# Repair cooldown: the task fires every 2 min, and a full chain restart kills
# live sessions. If a repair ran recently and the probe still fails, log and
# wait rather than restart-storming the chain (each restart re-drops the bots).
$RepairCooldownMin = 15
$repairStateFile = Join-Path $LogDir 'repair-state.json'
$lastRepairAt = [datetime]::MinValue
if (Test-Path $repairStateFile) {
    try { $lastRepairAt = [datetime](Get-Content $repairStateFile -Raw | ConvertFrom-Json).lastRepairAt } catch { }
}
$repairOnCooldown = ((Get-Date) - $lastRepairAt).TotalMinutes -lt $RepairCooldownMin

# Route-missing repair (#3205): TBXark registers its backends once, at startup,
# and skips one that does not answer then; that route stays 404 until TBXark
# restarts. The full repair restarts TBXark 10 s after relaunching sparfenyuk,
# whose RSM can need minutes while G: is slow (run-proxy.cmd waits up to 300 s
# for the drive). Measured on ai-01 in watchdog-20260923.log (local time): the
# full repair at 01:51:34 ended STILL DOWN (HTTP 404), and the LAN probe got
# 404 on the next 5 ticks, all on cooldown; a TBXark-only restart brought the
# route back. Waiting out that cooldown to run the full repair again re-runs
# the same race. Separate state file: this repair must neither arm nor reset
# the full repair's cooldown.
$RouteRepairCooldownMin = 10
# docker restart (20 s assumed, as above) + the route-repair-state write. The
# verification loop that follows is resumable (#3802) and is not budgeted here;
# the floor is the previous design's destructive allowance, 55 - 35 = 20 s.
$RouteRepairWorstCaseSec = 30
$routeRepairStateFile = Join-Path $LogDir 'route-repair-state.json'
$lastRouteRepairAt = [datetime]::MinValue
if (Test-Path $routeRepairStateFile) {
    try { $lastRouteRepairAt = [datetime](Get-Content $routeRepairStateFile -Raw | ConvertFrom-Json).lastRouteRepairAt } catch { }
}
# 3d real-call state (#4197): consecutive failures of the tools/call probe and
# the last hourly 'ok' log. Own file, deliberately NOT inside
# route-repair-state.json: 3b and 3d both rewrite that one wholesale for the
# shared cooldown, and a counter they clobber on every repair would not survive
# the cooldown window it is meant to cover.
$skAgentRealCallStateFile = Join-Path $LogDir 'skagent-realcall-state.json'
# #4897: OWN file for the 2 h window and the open episode, deliberately NOT
# skagent-realcall-state.json. Invoke-SkAgentRouteCheck rewrites that file
# wholesale on every failing tick and on every repair ({consecutiveFailures,
# lastOkLogAt} only), and the window is folded in AFTER it — so a window living
# there would be erased before each read and could never reach the threshold of
# 3, and a healthy tick would reset it (exactly what the decision forbids).
$skAgentWindowStateFile = Join-Path $LogDir 'skagent-window-state.json'
$toolListStateFile = Join-Path $LogDir 'toollist-guard-state.json'
$skAgentRealCallFailures = 0
$skAgentRealCallLastOkLogAt = [datetime]::MinValue
if (Test-Path $skAgentRealCallStateFile) {
    try {
        $rcState = Get-Content $skAgentRealCallStateFile -Raw | ConvertFrom-Json
        $skAgentRealCallFailures = [int]$rcState.consecutiveFailures
        $skAgentRealCallLastOkLogAt = [datetime]$rcState.lastOkLogAt
    } catch { }
}

$result = Test-E2E

# A timed-out probe buys one retry on a generous budget before we are allowed to
# call the chain down. The repair below stops the task, restarts sparfenyuk and
# restarts the container -- it drops every live bot session. That price is worth
# paying against a dead instance; it is pure damage against a slow shared drive,
# and on 2026-08-16 the script paid it twice in four minutes for a stall that
# resolved on its own by 00:52.
if (-not $result.Ok -and $result.TimedOut) {
    Write-Log 'WARN' "E2E probe spent its full 20s budget (latency=$($result.LatencyMs)ms) — that is slowness, not proof of death. Retrying once with ${SlowRetryTimeoutSec}s before concluding."
    $result = Invoke-McpProbe -Url $e2eUrl -TimeoutSec $SlowRetryTimeoutSec
    # Constant text on purpose (#3404): the previous form embedded the live
    # latency AND a nominal (~600ms) that had been false by 7x since 24/08.
    # A variable number changes the dedup digest every tick, defeating the
    # 15-min messageId bucket (~16 notes/day for one incident, #3276 résiduel).
    # The precise latency lives in the WARN log line above.
    if ($result.Ok) { $script:alerts += 'chain-slow: probe succeeded past its 20s budget (see local watchdog log)' }
}

if ($result.Ok) {
    if ($result.LatencyMs -ge 20000) {
        # No hardcoded nominal here anymore (#3404): "~600ms" was true when
        # written (commit 33acef1e) and false by 7x eleven days later -- a
        # nominal engraved in text is a regression made invisible. Regime
        # shifts vs baseline are watched by Test-LatencyShift below; this
        # line only reports that the probe outran its own budget.
        Write-Log 'OK' "E2E chain healthy but SLOW (REAL tool call, latency=$($result.LatencyMs)ms vs 20s probe budget) — reported, NOT repaired."
    } else {
        Write-Log 'OK'   "E2E chain healthy (REAL tool call, latency=$($result.LatencyMs)ms)"
    }

    # #3404: the 24/08 regression (median 277 ms -> ~4 340 ms, 13x, 10 days
    # stable) held entirely under the 20 s budget above. This is the signal
    # that would have caught it at midday on 24/08. Report-only.
    $latencyShift = Test-LatencyShift
    if ($latencyShift) { $script:alerts += $latencyShift }
} else {
    $bodyExcerpt = ($result.Body -replace '\s+', ' ').Substring(0, [Math]::Min(180, $result.Body.Length))
    Write-Log 'FAIL' "E2E chain DOWN (HTTP $($result.Status), latency=$($result.LatencyMs)ms) — $bodyExcerpt"

    # Differential probe: is the wedge in our backend or upstream (IIS/ARR/network)?
    # Only meaningful when the e2e probe genuinely leaves this machine — see
    # Test-UrlIsLocalHop. Until 2026-08-16 the condition was $e2eUrl -ne $lanUrl,
    # which compares two spellings of the same hop and grants the upstream
    # verdict on a difference of text.
    #
    # Second measurement of the same night, taken on main by 155db6df: a GDrive
    # flap made the e2e spelling time out at 20s while the LAN spelling squeaked
    # through at 15s, and this branch mislabeled a purely local slowdown as an
    # upstream wedge. Same defect, caught twice, hours apart.
    #
    # 155db6df gated the branch on $e2eUrl -match 'mcp-tools\.myia\.io'. That
    # closes this instance and no other: it hardcodes today's edge hostname, so
    # a renamed edge or a second one silently changes the verdict, and it keeps
    # naming po-2023 in the log line. Test-UrlIsLocalHop asks the question the
    # verdict actually rests on — does this probe leave the host — by resolving
    # both URLs and comparing against our own addresses. No hostname is spelled
    # out anywhere, and no machine is accused.
    $lanResult = Test-Lan

    # The same argument as above, applied to the probe that actually DECIDES the
    # repair. Until po-2025 reviewed this PR the retry covered only the E2E side,
    # so a GDrive stall outliving 20+60+20s still reached the destructive branch
    # -- a hundred seconds later than before, but just as destructively. The
    # budget was never the guard; the reasoning is: the failure this repair
    # exists for (a dead RSM instance inside a live sparfenyuk) answers in under
    # 100 ms with isError:true, so it can NEVER present as a timeout.
    if (-not $lanResult.Ok -and $lanResult.TimedOut) {
        if ((Get-RunSecondsLeft) -ge $SlowRetryTimeoutSec) {
            Write-Log 'WARN' "LAN probe spent its full 20s budget (latency=$($lanResult.LatencyMs)ms) — retrying once with ${SlowRetryTimeoutSec}s before deciding anything destructive."
            $lanResult = Invoke-McpProbe -Url $lanUrl -TimeoutSec $SlowRetryTimeoutSec
        } else {
            Write-Log 'WARN' "LAN probe spent its full 20s budget (latency=$($lanResult.LatencyMs)ms); the ${SlowRetryTimeoutSec}s retry does not fit in the $([int](Get-RunSecondsLeft))s left before the task's time limit — not retrying."
        }
    }

    if ($lanResult.Ok -and $probesAreDistinctHops) {
        # Names no machine: this host knows that the wedge is NOT in its own
        # backend, and nothing more. The previous wording asserted "IIS/ARR on
        # po-2023" -- a conclusion the probe cannot support, and the same false
        # attribution the hop guard above was written to stop producing.
        Write-Log 'WARN' "LAN backend HEALTHY (latency=$($lanResult.LatencyMs)ms) — wedge is upstream of $env:COMPUTERNAME (reverse proxy / network), NOT in this backend. NOT restarting."
        $script:alerts += "upstream-issue: e2e-http-$($result.Status) lan-ok"
        $result = $lanResult  # final result reflects backend health (OK), not E2E
    } elseif ($lanResult.Status -eq 404 -and (Test-SparfenyukRoute)) {
        # TBXark answers 404 for a route it never registered (an unknown name
        # gets the same 404, in 3 ms), while sparfenyuk serves that route: the
        # backend is up and TBXark skipped it at startup. Only a TBXark restart
        # registers it again. The full repair does not apply, since it would
        # restart the sparfenyuk that is fine and re-run the race that produced
        # the 404, and neither does its cooldown.
        $minutesSinceRouteRepair = ((Get-Date) - $lastRouteRepairAt).TotalMinutes
        if ($minutesSinceRouteRepair -lt $RouteRepairCooldownMin) {
            Write-Log 'WARN' "TBXark has no RSM route (LAN HTTP 404) although sparfenyuk serves it, but TBXark was restarted $([math]::Round($minutesSinceRouteRepair,0)) min ago (< $RouteRepairCooldownMin) — waiting, not restarting"
            $script:alerts += 'route-missing-restart-on-cooldown'
        } elseif ((Get-RunSecondsLeft) -lt $RouteRepairWorstCaseSec) {
            Write-Log 'WARN' "TBXark has no RSM route (LAN HTTP 404) although sparfenyuk serves it, but a TBXark restart needs ${RouteRepairWorstCaseSec}s and $([int](Get-RunSecondsLeft))s are left before the task's time limit — deferring to the next tick."
            $script:alerts += 'route-missing-restart-deferred: not enough run time left'
        } else {
            Write-Log 'WARN' "TBXark has no RSM route (LAN HTTP 404) while sparfenyuk serves it on :9091 — restarting TBXark alone."
            $w = $null
            if ($Mode -eq 'dry-run') {
                Write-Log 'INFO' 'DRY-RUN: would docker restart myia-mcp-proxy (TBXark only)'
                $result = Test-E2E
            } else {
                & docker restart myia-mcp-proxy 2>&1 | Out-Null
                $script:repairs += 'tbxark-restart(route-missing)'
                # Written before the wait: a run cut by the task limit must
                # still arm the cooldown (22/09, two full repairs 2 min apart).
                @{ lastRouteRepairAt = (Get-Date).ToString('o') } | ConvertTo-Json | Set-Content -Path $routeRepairStateFile -Encoding utf8
                $w = Wait-ForPostRepairRecovery
                $result = $w.Result
            }
            if ($result.Ok) {
                Write-Log 'OK' "E2E chain recovered after TBXark-only restart (latency=$($result.LatencyMs)ms)"
            } elseif ($w -and $w.Deferred) {
                $script:deferredVerifications += 'route-repair-unverified: run budget ended before the chain answered — next tick re-probes (repair recorded)'
                Write-Log 'WARN' "TBXark-only restart done but the chain has not answered yet$(if ($result) { " (last probe HTTP $($result.Status))" } else { ' (no probe fitted in the run budget)' }) — verdict deferred to the next tick."
            } else {
                Write-Log 'ERROR' "E2E chain STILL DOWN after TBXark-only restart (HTTP $($result.Status))"
                $script:alerts += "e2e-still-down-after-tbxark-restart: http-$($result.Status)"
            }
        }
    } elseif ($lanResult.TimedOut) {
        # Both probes ran out of clock, the second one on a 60s budget. That is
        # 100+ seconds of silence, which is a lot -- and still not the signature
        # of the fault this repair treats. Restarting here trades a stall that
        # may clear itself (00:48 -> healthy at 00:52) for a certainty: every
        # live bot session dropped. Report it and let the next tick decide.
        Write-Log 'WARN' "LAN probe still timing out (latency=$($lanResult.LatencyMs)ms) — unresponsive is not dead. Deferring repair to the next tick."
        $script:alerts += "chain-unresponsive-repair-deferred: e2e-and-lan-both-timed-out"
    } elseif ($repairOnCooldown) {
        Write-Log 'WARN' "chain still down but repair is on cooldown (last repair $([math]::Round(((Get-Date) - $lastRepairAt).TotalMinutes,0)) min ago < $RepairCooldownMin) — waiting, not restarting"
        $script:alerts += "chain-down-repair-on-cooldown"
    } elseif (($sparfenyuk = Get-SparfenyukVerdict).Verdict -notin @('dead', 'port-down')) {
        # #3898: only a closed port or a fast failure of a direct tool call
        # proves sparfenyuk dead; every other verdict leaves it running. The
        # verdict is taken inside the condition because it can cost a 60 s
        # probe, and the run-time guard below must be read after that probe.
        switch ($sparfenyuk.Verdict) {
            'booting' {
                Write-Log 'WARN' "Backend DOWN at the tool-call level (LAN HTTP $($lanResult.Status)), but MCP-Proxy-RSM was started $([int](Get-SparfenyukRestartAgeSec))s ago (< ${RestartInFlightSec}s): a restart is already in flight — not stacking a second one."
                $script:deferredVerifications += 'restart-in-flight: MCP-Proxy-RSM was started less than 3 min ago by another actor — next tick re-probes'
            }
            'slow' {
                Write-Log 'WARN' "sparfenyuk answered a real tool call directly on :9091 (latency=$($sparfenyuk.Probe.LatencyMs)ms) after the TBXark path failed (LAN HTTP $($lanResult.Status)) — alive, NOT restarting it."
                $recheck = if ((Get-RunSecondsLeft) -ge 30) { Test-Lan } else { $null }
                if ($recheck -and $recheck.Ok) {
                    Write-Log 'OK' "TBXark path answers again (latency=$($recheck.LatencyMs)ms) — transient, nothing repaired."
                    $result = $recheck
                } else {
                    $script:alerts += 'backend-alive-not-restarted: sparfenyuk answers directly, the TBXark path still fails'
                }
            }
            'unresponsive' {
                Write-Log 'WARN' "sparfenyuk listens on :9091 but a direct tool call got no answer in ${DirectProbeTimeoutSec}s — unresponsive is not dead. Deferring repair to the next tick."
                $script:alerts += 'chain-unresponsive-repair-deferred: direct-sparfenyuk-timed-out'
            }
            'no-time' {
                Write-Log 'WARN' "Backend DOWN at the tool-call level (LAN HTTP $($lanResult.Status)), but the ${DirectProbeTimeoutSec}s direct sparfenyuk probe does not fit in the $([int](Get-RunSecondsLeft))s left — deferring to the next tick."
                $script:alerts += 'chain-down-repair-deferred: not enough run time left for the direct sparfenyuk probe'
            }
        }
    } elseif ((Get-RunSecondsLeft) -lt $RepairWorstCaseSec) {
        # A repair cut by the task limit between Stop and Start leaves
        # sparfenyuk stopped; cut before the state write, it leaves the
        # cooldown unarmed (22/09: two repairs two minutes apart). A dead
        # instance answers fast, so the next tick reaches this point early
        # and repairs with the time it needs.
        Write-Log 'WARN' "Backend DOWN at the tool-call level (LAN HTTP $($lanResult.Status)), but a full repair needs ${RepairWorstCaseSec}s and $([int](Get-RunSecondsLeft))s are left before the task's time limit — deferring to the next tick."
        $script:alerts += 'chain-down-repair-deferred: not enough run time left for a full repair'
    } else {
        Write-Log 'WARN' "Backend DOWN at the tool-call level (LAN HTTP $($lanResult.Status)), sparfenyuk verdict '$($sparfenyuk.Verdict)' — running full repair sequence."

        # 2026-08-15 lesson: a listening sparfenyuk is NOT a healthy sparfenyuk.
        # The outage lived 2.5 days precisely because "port 9091 up" skipped
        # the restart while the RSM instance inside was dead (init OK, every
        # tool call isError). Since #3898 the direct tool call above tells that
        # case ('dead', fast isError) from a live one ('slow'); once a repair
        # is decided it is still ALWAYS the full sequence, proven end-to-end
        # that night: stop+start the task (fresh sparfenyuk AND fresh RSM
        # child), then restart TBXark (stale-session cache #2023).
        try {
            $w = $null
            if ($Mode -eq 'dry-run') {
                Write-Log 'INFO' 'DRY-RUN: would Stop+Start MCP-Proxy-RSM then docker restart myia-mcp-proxy'
                $result = Test-E2E
            } else {
                # #3898: a /status timeout on a listening port is not a closed
                # port -- read both before the Stop, the label says which.
                $restartLabel = Get-SparfenyukRestartLabel -StatusOk (Test-Sparfenyuk) -Listening (Test-SparfenyukListening)
                Stop-ScheduledTask -TaskName 'MCP-Proxy-RSM' -ErrorAction SilentlyContinue
                Start-Sleep -Seconds 3
                Start-ScheduledTask -TaskName 'MCP-Proxy-RSM' -ErrorAction Stop
                $script:repairs += $restartLabel
                Start-Sleep -Seconds 10
                & docker restart myia-mcp-proxy 2>&1 | Out-Null
                $script:repairs += 'tbxark-restart'
                # Written BEFORE the verification wait (22/09 lesson): a run cut
                # during the wait must still arm the cooldown. What must not be
                # cut is the destructive part above — that is exactly what
                # $RepairWorstCaseSec budgets, and nothing more.
                @{ lastRepairAt = (Get-Date).ToString('o') } | ConvertTo-Json | Set-Content -Path $repairStateFile -Encoding utf8
                $w = Wait-ForPostRepairRecovery
                $result = $w.Result
            }
        } catch {
            Write-Log 'ERROR' "Repair sequence failed: $($_.Exception.Message)"
            $script:alerts += "repair-failed: $($_.Exception.Message)"
            $result = Test-E2E
        }

        if ($result.Ok) {
            Write-Log 'OK' "E2E chain recovered after full repair sequence (latency=$($result.LatencyMs)ms)"
        } elseif ($w -and $w.Deferred) {
            $script:deferredVerifications += 'full-repair-unverified: run budget ended before the chain answered — next tick re-probes (repair recorded)'
            Write-Log 'WARN' "Full repair done but the chain has not answered yet$(if ($result) { " (last probe HTTP $($result.Status))" } else { ' (no probe fitted in the run budget)' }) — verdict deferred to the next tick, no alert emitted."
        } else {
            Write-Log 'ERROR' "E2E chain STILL DOWN after full repair sequence (HTTP $($result.Status)) — needs human eyes (GDrive? RSM code?)"
            $script:alerts += "e2e-still-down-after-full-repair: http-$($result.Status)"
        }
    }
}

# 3d: outside the RSM branches on purpose -- the 11/10 outage had a healthy
# RSM chain.
$skAgentCheckVerdict = Invoke-SkAgentRouteCheck
# #4897: the 2 h window is updated HERE, at top level and AFTER the check, never
# inside it: the check's repair paths rewrite skagent-realcall-state.json
# wholesale, so a window update done inside them would race the counter. The
# window itself lives in skagent-window-state.json, which the check never writes.
# Telemetry only — a failure here is logged and never changes the run's outcome.
try {
    $skAgentWindowVerdict = Update-SkAgentFailureWindow -Kind $skAgentCheckVerdict
    $skAgentInWindow = 0
    try { $skAgentInWindow = @((Get-Content $skAgentWindowStateFile -Raw | ConvertFrom-Json).windowFailures).Count } catch { }
    Write-Log 'INFO' "sk-agent window: $skAgentCheckVerdict -> $skAgentWindowVerdict ($skAgentInWindow failure(s) inside ${SkAgentWindowMinutes} min)"
} catch {
    Write-Log 'WARN' "sk-agent window update failed: $($_.Exception.Message)"
}

# 3e (#5757): after 3b/3d, so a relay restarted above is not restarted twice.
try {
    $toolListVerdicts = @(Invoke-ToolListGuard)
    if ($toolListVerdicts) { Write-Log 'INFO' "tool-list guard: $($toolListVerdicts -join ' ')" }
} catch {
    Write-Log 'WARN' "tool-list guard failed: $($_.Exception.Message)"
}

# ---------- summary + event log ----------
if ($script:repairs.Count -gt 0) {
    # The event log carries the same three-state verdict as the fleet note: a
    # deferred repair must not be written down as a failure there either.
    $summary = "Watchdog repaired MCP chain: $($script:repairs -join ', '); final=$(if($result.Ok){'OK'}elseif($script:deferredVerifications.Count -gt 0){'UNVERIFIED (chain had not answered when the run budget ended)'}else{"FAIL HTTP $($result.Status)"})"
    Write-Log 'INFO' $summary
    # Event log (EventLog "Application" - source must exist; use fallback if not registered)
    try {
        $src = 'MCP-Chain-Watchdog'
        if (-not [System.Diagnostics.EventLog]::SourceExists($src)) {
            New-EventLog -LogName Application -Source $src -ErrorAction SilentlyContinue
        }
        Write-EventLog -LogName Application -Source $src -EventId 1000 -EntryType Information -Message $summary -ErrorAction SilentlyContinue
    } catch {}
}

if ($script:alerts.Count -gt 0) {
    $alertMsg = "Watchdog ALERT: $($script:alerts -join '; ')"
    Write-Log 'ALERT' $alertMsg
    try {
        $src = 'MCP-Chain-Watchdog'
        if (-not [System.Diagnostics.EventLog]::SourceExists($src)) {
            New-EventLog -LogName Application -Source $src -ErrorAction SilentlyContinue
        }
        Write-EventLog -LogName Application -Source $src -EventId 2000 -EntryType Error -Message $alertMsg -ErrorAction SilentlyContinue
    } catch {}
}

# ---------- fleet telemetry emission (#3394) ----------
# One note per run, max: repairs/alerts take precedence over the heartbeat.
# Heartbeat throttle: the task fires every 2 min; a note per tick would spam
# the machine dashboard and feed the 92% auto-condensation for nothing. 6h =
# 4 lines/day. On a chain that stays healthy, silence beyond ~2x this interval
# means the watchdog itself is dead — see verify-watchdog-deployment.ps1.
$HeartbeatIntervalHours = 6
if ($script:repairs.Count -gt 0 -or $script:alerts.Count -gt 0 -or $script:deferredVerifications.Count -gt 0) {
    $parts = @()
    if ($script:repairs.Count -gt 0) { $parts += "repaired: $($script:repairs -join ', ')" }
    if ($script:alerts.Count -gt 0)  { $parts += "alerts: $($script:alerts -join '; ')" }
    if ($script:deferredVerifications.Count -gt 0) { $parts += "deferred: $($script:deferredVerifications -join '; ')" }
    # UNVERIFIED is a distinct final state, not a cosmetic third value: it means
    # "the repair was performed and the chain has not answered yet". Folding it
    # into DOWN is exactly the 22/09 false alert this change removes.
    $parts += "final=$(if ($result.Ok) { 'OK' } elseif ($script:deferredVerifications.Count -gt 0) { 'UNVERIFIED' } else { 'DOWN' })"
    $note = (($parts -join ' | ') -replace '\s+', ' ')
    if ($note.Length -gt 300) { $note = $note.Substring(0, 300) }
    $null = Publish-FleetNote -Level 'WARN' -Text $note
} elseif ($result.Ok) {
    $heartbeatStateFile = Join-Path $LogDir 'heartbeat-state.json'
    $lastHeartbeatAt = [datetime]::MinValue
    if (Test-Path $heartbeatStateFile) {
        try { $lastHeartbeatAt = [datetime](Get-Content $heartbeatStateFile -Raw | ConvertFrom-Json).lastHeartbeatAt } catch { }
    }
    if (((Get-Date) - $lastHeartbeatAt).TotalHours -ge $HeartbeatIntervalHours) {
        if (Publish-FleetNote -Level 'INFO' -Text "alive: E2E chain healthy (latency=$($result.LatencyMs)ms)") {
            @{ lastHeartbeatAt = (Get-Date).ToString('o') } | ConvertTo-Json | Set-Content -Path $heartbeatStateFile -Encoding utf8
        }
    }
}

# ---------- log rotation ----------
try {
    Get-ChildItem -Path $LogDir -Filter 'watchdog-*.log' -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$LogRetentionDays) } |
        Remove-Item -Force -ErrorAction SilentlyContinue
} catch {}

# Exit code : 0 if final state OK, 1 if repair failed OR the verdict was deferred
# (a deferred verdict is not a failure — it is an unfinished observation, and
# exiting 1 keeps it visible to the task scheduler, whose restart-on-failure
# re-runs this script with a fresh 2-min budget ~1 min later. That re-run finds
# the repair on cooldown and only re-probes, which is precisely the "next tick
# re-probes" contract. A run that ended OK still exits 0.)
if ($result.Ok) { exit 0 } else { exit 1 }
