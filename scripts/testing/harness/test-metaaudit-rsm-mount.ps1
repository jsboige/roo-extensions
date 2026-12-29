# Static harness: start-meta-audit.ps1 must actually MOUNT roo-state-manager in the
# spawned claude, and its post-run check must see the truth.
#
# The defects this pins (measured po-2026 2026-09-14, #3575 — 2 no-RSM cycles in 9 runs):
#   1. The pre-flight ensure-build-fresh invocation carried no -RepoRoot. Under the schtask
#      chain (wscript/VBS) the CWD is outside the repo, so the child's own git-rev-parse
#      found nothing and every single run since deployment logged
#      "[SKIP] Not in a git repo and -RepoRoot not given" — the one known reproducible
#      cause of "RSM absent at spawn" (#2822) was never pre-flighted by any run.
#   2. The spawn gave the headless child no MCP startup budget. Both failing cycles ran on
#      a cold machine (09-10: boot 23:40, spawn 23:46; 08-25: 6h without any claude
#      process) and lost the ENTIRE MCP layer — 0 mcp__* tool_use across ALL servers, empty
#      stderr, exit 0. RSM's cold warmup alone measures 75-90s, past the default ~30s MCP
#      startup timeout, after which claude -p proceeds without the failed servers.
#   3. The post-run check counted SUBSTRING hits of "mcp__roo-state-manager", which match
#      the agent's own prose about the absent tools: both failing cycles were declared "OK"
#      (8 and 14 hits) on sessions containing 0 actual RSM call.
#
# Pure: reads the production script as text + AST. No network, no disk writes, no schtask,
# no Windows dependency — runs on ubuntu-latest pwsh alongside the other wired harnesses.

$ErrorActionPreference = 'Stop'
$script:Fails = 0

function Assert-That([string]$Label, [bool]$Condition) {
    if ($Condition) { Write-Host "  OK   $Label" }
    else { $script:Fails++; Write-Host "  FAIL $Label" -ForegroundColor Red }
}

$Target = Join-Path $PSScriptRoot '..' '..' 'scheduling' 'start-meta-audit.ps1'
$Target = [System.IO.Path]::GetFullPath($Target)
Write-Host "=== meta-audit RSM mount harness ==="
Write-Host "Target: $Target"

if (-not (Test-Path $Target)) {
    Write-Host "  FAIL start-meta-audit.ps1 introuvable" -ForegroundColor Red
    exit 1
}

$Text = Get-Content $Target -Raw
$Lines = Get-Content $Target
$ParseErrors = $null
[System.Management.Automation.Language.Parser]::ParseFile($Target, [ref]$null, [ref]$ParseErrors) | Out-Null
Assert-That "le script production parse sans erreur" (@($ParseErrors).Count -eq 0)

# --- 1. Pre-flight: -RepoRoot passe a ensure-build-fresh ----------------------
# Sans lui, le CWD de la chaine schtask (System32) fait SKIPper le pre-flight
# build-fresh — la cause connue #2822 n'etait donc jamais eliminee avant le spawn.
Assert-That "ensure-build-fresh recoit -RepoRoot (SKIP systematique sinon, #3575)" `
    ($Text -match '-File\s+\$EnsureBuildScript\s+-RepoRoot\s+\$RepoRoot\.Path')

# --- 2. Budget MCP herite par l'enfant, AVANT le Start-Process ----------------
$StartProcLine = @($Lines | Select-String -Pattern '-FilePath\s+\$ClaudeCmd' | Select-Object -First 1)
Assert-That "le Start-Process du spawn est identifiable" ($StartProcLine.Count -eq 1)

foreach ($pair in @(
    @{ Env = 'MCP_TIMEOUT';    Var = 'McpStartupTimeoutMs'; Ms = '180000' },
    @{ Env = 'MCP_TOOL_TIMEOUT'; Var = 'McpToolTimeoutMs';   Ms = '900000' }
)) {
    $assign = @($Lines | Select-String -Pattern ("^\s*\`$env:{0}\s*=" -f $pair.Env))
    Assert-That "`$env:$($pair.Env) est pose (une affectation)" ($assign.Count -eq 1)
    if ($assign.Count -eq 1 -and $StartProcLine.Count -eq 1) {
        Assert-That "`$env:$($pair.Env) est pose AVANT le Start-Process" `
            ($assign[0].LineNumber -lt $StartProcLine[0].LineNumber)
    }
    # Valeur single-source : la constante porte le literal, l'affectation la reference.
    # Un literal recopie dans l'affectation deriverait silencieusement de la preview.
    $lit = @($Lines | Select-String -Pattern ("^\s*\`${0}\s*=\s*'{1}'" -f $pair.Var, $pair.Ms))
    Assert-That "`$$($pair.Var) = '$($pair.Ms)' defini une seule fois" ($lit.Count -eq 1)
    Assert-That "l'affectation env reference la constante (pas un literal)" `
        ($Text -match ("\`$env:{0}\s*=\s*\`${1}" -f $pair.Env, $pair.Var))
}

# --- 2b. PLANCHER, pas override (review #3648) ---------------------------------
# Le setting flotte documente est 300000 (PROJECT_MEMORY.md, setx machine-wide pour
# le chargement lent de semantic_kernel) : le spawn ne doit jamais ABAISSER un
# budget de demarrage herite plus grand que la constante de base.
$FloorCompare = @($Lines | Select-String -Pattern '\[int64\]\$env:MCP_TIMEOUT\s+-gt\s+\[int64\]\$McpStartupTimeoutMs')
Assert-That "180000 est un PLANCHER : comparaison -gt avec la valeur heritee" ($FloorCompare.Count -eq 1)
$FloorAssign = @($Lines | Select-String -Pattern '^\s*\$McpStartupTimeoutMs\s*=\s*\$env:MCP_TIMEOUT\s*$')
Assert-That "une valeur heritee plus grande est preservee (affectation depuis env)" ($FloorAssign.Count -eq 1)

# --- 3. Compteur post-run : tool_use reels, pas des sous-chaines -------------
Assert-That "le post-run parse les blocs tool_use (compteur d'appels reels)" `
    ($Text -match "\`$Block\.type -eq 'tool_use'" -and $Text -match "\`$Block\.name -match \`$RsmNameRegex")
# #5914 (#2190, step 4): the server is split into two entry points. The counter accepts the
# historical name and the two split names from ONE list — the filter and the counter are
# derived from it, never a second copy of the pattern.
$PrefixList = @($Lines | Select-String -Pattern '^\s*\$RsmToolPrefixes\s*=\s*@\(')
Assert-That "une seule liste des prefixes du serveur" ($PrefixList.Count -eq 1)
$PrefixLine = if ($PrefixList.Count -eq 1) { $PrefixList[0].Line } else { '' }
foreach ($Prefix in @('mcp__roo-state-manager__', 'mcp__vibesync__', 'mcp__vibe-conversations__')) {
    Assert-That "le prefixe $Prefix est dans la liste" ($PrefixLine -match [regex]::Escape("'$Prefix'"))
}
Assert-That "le filtre de ligne est derive de la liste" ($Text -match '-notmatch \$RsmPrefixAlternation')
Assert-That "le compteur est derive de la liste" ($Text -match '-match \$RsmNameRegex')
Assert-That "le nom mcp__vibesync__roosync_dashboard compte comme roosync_dashboard" `
    ($Text -match "'mcp__vibesync__roosync_dashboard'")
# #5492 (revue, P2) : le balayage lit aussi les entrees `user` (un tool_result est le recu
# d'un append). Le COMPTEUR d'appels reste borne aux messages assistant : son increment doit
# tenir entre la branche `assistant` et la branche `user` qui la suit.
$AssistantBranch = @($Lines | Select-String -Pattern "if \(\`$Entry\.type -eq 'assistant'\) \{")
$UserBranch = @($Lines | Select-String -Pattern "\} elseif \(\`$Entry\.type -eq 'user'\) \{")
$CounterLine = @($Lines | Select-String -Pattern '^\s*\$RsmCallCount\+\+')
Assert-That "le compteur borne aux messages assistant (prose/snapshots exclus)" `
    ($AssistantBranch.Count -eq 1 -and $UserBranch.Count -eq 1 -and $CounterLine.Count -eq 1 -and `
        $AssistantBranch[0].LineNumber -lt $CounterLine[0].LineNumber -and `
        $CounterLine[0].LineNumber -lt $UserBranch[0].LineNumber)

# Review #3648: la premiere version de ce pattern portait un backtick parasite avant
# $SessionJsonl — en single-quoted PS le backtick est un literal et $ une ancre
# fin-de-ligne, donc le regex ne pouvait JAMAIS matcher et l'assertion d'absence
# ci-dessous passait toujours (14/15 assertions effectives). Le self-test garantit
# desormais que le pattern detecte reellement la forme ancienne qu'il doit bannir.
$OldGrepPattern = 'Select-String\s+-Path\s+\$SessionJsonl\.FullName\s+-Pattern\s+"mcp__roo-state-manager"'
$OldGrepForm = 'Select-String -Path $SessionJsonl.FullName -Pattern "mcp__roo-state-manager"'
Assert-That "le pattern de detection du vieux grep MATCH la forme ancienne (garde contre l'assertion inerte)" `
    ($OldGrepForm -match $OldGrepPattern)
Assert-That "l'ancien grep par sous-chaine 'mcp__roo-state-manager' est ABSENT (comptait la prose)" `
    (-not ($Text -match $OldGrepPattern))

# --- 4. La preview DryRun montre le budget qu'elle executera -------------------
$PreviewEnv = @($Lines | Select-String -Pattern 'env au spawn: MCP_TIMEOUT=\$McpStartupTimeoutMs')
Assert-That "la preview DryRun expose le budget MCP (single-source avec le spawn)" ($PreviewEnv.Count -eq 1)

Write-Host ""
if ($script:Fails -gt 0) {
    Write-Host "=== $($script:Fails) assertion(s) en echec ===" -ForegroundColor Red
    exit 1
}
Write-Host "=== toutes les assertions passent ==="
exit 0
