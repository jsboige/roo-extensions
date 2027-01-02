# Regression harness: the meta-audit prompt must point the meta-analyst at the long-duration
# sources (user request 30/11/2026), not only at 72 h of live dashboards plus 10 raw archive files.
#
# Before this change the prompt never named the PostgreSQL dashboard journal (census), the RSM
# tool usage statistics, the user-words journals or the claudish traffic tool. Measured on
# 30/11: since 25/10, only 4 of the 9 seats had published a [META] report.
#
# Dynamic where it matters: the $Prompt here-string is EXTRACTED FROM THE PRODUCTION AST and
# evaluated with fixture variables, so the assertions read the text the agent actually receives.
# This catches the PowerShell trap that a static grep misses: inside @"..."@ a single backtick
# is an escape (`t before "type" renders a TAB), so markdown code spans must be doubled.
# No spawn, no schtask, no host state. Runs under Windows PowerShell 5.1 and pwsh 7.

$ErrorActionPreference = 'Stop'
$script:Fails = 0

function Assert-That([string]$Label, [bool]$Condition) {
    if ($Condition) { Write-Host "  OK   $Label" }
    else { $script:Fails++; Write-Host "  FAIL $Label" -ForegroundColor Red }
}

Write-Host "=== meta-audit long-duration sources harness ==="
Write-Host "Engine: PowerShell $($PSVersionTable.PSVersion)"

$Target = [System.IO.Path]::GetFullPath([System.IO.Path]::Combine($PSScriptRoot, '..', '..', 'scheduling', 'start-meta-audit.ps1'))
if (-not (Test-Path $Target)) {
    Write-Host "  FAIL start-meta-audit.ps1 introuvable ($Target)" -ForegroundColor Red
    exit 1
}

$ParseErrors = $null
$Ast = [System.Management.Automation.Language.Parser]::ParseFile($Target, [ref]$null, [ref]$ParseErrors)
Assert-That "le script production parse sans erreur" (@($ParseErrors).Count -eq 0)

$Assign = $Ast.FindAll({
    param($n)
    $n -is [System.Management.Automation.Language.AssignmentStatementAst] -and $n.Left.Extent.Text -eq '$Prompt'
}, $true) | Select-Object -First 1
Assert-That "l'affectation `$Prompt existe dans l'AST" ($null -ne $Assign)
if ($null -eq $Assign) { exit 1 }

# Fixture variables consumed by the here-string.
$MachineName = 'myia-fixture'
$Today = '2026-11-30'
$ActiveExtension = 'ZooCode'
$ActiveTasksPath = 'X:\fixture\tasks'
$Prompt = Invoke-Expression $Assign.Right.Extent.Text

Assert-That "le prompt rendu ne contient aucune tabulation (backtick simple dans le here-string)" (-not $Prompt.Contains("`t"))

$s = $Prompt.IndexOf('### 0bis.')
$e = $Prompt.IndexOf('### 1. Conversations')
Assert-That "la section 0bis existe" ($s -ge 0)
Assert-That "la section 0bis precede l'etape 1" ($s -ge 0 -and $e -gt $s)
if ($s -lt 0 -or $e -le $s) { Write-Host "FAILED: $script:Fails"; exit 1 }
$Block = $Prompt.Substring($s, $e - $s)

Assert-That "census du journal PG nomme" ($Block -match 'action: "census", type: "global"')
Assert-That "census borne par since (fenetre de 30 jours rendue)" ($Block -match 'since: "\d{4}-\d{2}-\d{2}T00:00:00Z"')
Assert-That "consigne : type toujours passe au census" ($Block -match 'TOUJOURS `type`')
Assert-That "piege raw_decode documente" ($Block -match 'raw_decode')
Assert-That "repli categorie 8 si PG muet" ($Block -match 'success: false')
Assert-That "marqueur de coupure a 300 000 caracteres nomme" ($Block -match '--- OUTPUT TRUNCATED AT 300000 CHARACTERS ---')
Assert-That "reprise par since apres une coupure : moins 1 s, jamais plus" ($Block -match 'dernier message decode moins 1 s' -and $Block -notmatch '\+ 1 s')
Assert-That "reprise : since inclusif, dedoublonnage par id" ($Block -match 'INCLUSIF' -and $Block -match 'ecarte par `id`')
Assert-That "census borne par maxChars : reprise par truncation.resume.since (#5342)" ($Block -match '`maxChars: 250000`' -and $Block -match 'since = `truncation\.resume\.since`' -and $Block -match 'sans `truncation`')
Assert-That "borne d'archivage du census dite" ($Block -match 'lignes deja archivees' -and $Block -match 'reste aux etapes 0-1')
Assert-That "un compte sur sortie coupee est un minimum" ($Block -match 'un minimum, jamais un total')
Assert-That "comptes d'abord : census agrege nomme (#5042)" ($Block -match 'leadingTokens: true, aggregate: true, format: "json"')
Assert-That "comptes : censusCounts et ses axes nommes" ($Block -match 'censusCounts' -and $Block -match 'byDayTag' -and $Block -match 'byAuthor')
Assert-That "corps ensuite, sur fenetre etroite, sans aggregate" ($Block -match 'fenetre etroite' -and $Block -match 'sans `aggregate`')
Assert-That "repli si le RSM du siege precede #5042" ($Block -match 'n''a pas de `censusCounts`' -and $Block -match 'precede #5042')
Assert-That "tool_usage_stats nomme avec start_date" ($Block -match 'action: "tool_usage_stats", start_date: "\d{4}-\d{2}-\d{2}"')
Assert-That "relance unique apres timeout du rescan" ($Block -match 'relance UNE fois')
# #5108: the call serves a freshness state; `computing` carries zero counters that are not a measure.
Assert-That "etat de fraicheur lu avant tout chiffre (#5108)" ($Block -match 'lis `state` avant tout chiffre')
Assert-That "computing n'est pas zero erreur" ($Block -match '`computing` = aucune mesure' -and $Block -match 'ce n''est PAS zero erreur')
Assert-That "repli si le RSM du siege precede #5108" ($Block -match 'Sans champ `state`' -and $Block -match 'precede #5108')
# #5292 (ms#2151): a file known to be unparsable is a hole the scan can close over: `state`
# reads `fresh` while its content is absent, so a complete-looking total is a minimum.
Assert-That "fresh avec fichiers illisibles : le total est un minimum, le champ nomme (roo-extensions #5328)" ($Block -match '`files_unreadable` >= 1' -and $Block -match 'absent des totaux' -and $Block -match 'ce champ avec le chiffre')
Assert-That "repli si le RSM du siege precede #5292" ($Block -match 'Sans champ `files_unreadable`' -and $Block -match 'precede #5292')
Assert-That "tier PG des conversations nomme" ($Block -match 'conversation_browser\(action: "list"')
Assert-That "conversations bornees par startDate en stats compactes" ($Block -match 'startDate: "\d{4}-\d{2}-\d{2}", compactStats: true')
Assert-That "timeout de list rapporte non mesure, jamais aucune conversation" ($Block -match 'non mesure \(timeout list\)' -and $Block -match 'jamais .{1,3}aucune conversation')
Assert-That "statistiques des messages nommees, borne du pool dite" ($Block -match 'roosync_messages\(action: "stats"\)' -and $Block -match 'serie messages est bornee')
Assert-That "journal user-words nomme" ($Block -match 'user-words-journal\.jsonl')
Assert-That "garde de confidentialite des paroles du user" ($Block -match 'aucun verbatim')
Assert-That "claudish_traffic nomme" ($Block -match 'claudish_traffic\(bucket_minutes')
Assert-That "garde du creux 05-07Z pour les lectures lourdes claudish" ($Block -match '05-07Z')

# The report format must ask for the 0bis sources: on 30/11 a first shot skipped 3 of the 6
# sources in 7 min out of 110 min, and the format it followed never named them.
$f = $Prompt.IndexOf('Format du rapport')
$c = $Prompt.IndexOf('### Couverture des sources 0bis')
$d = $Prompt.IndexOf('### Dashboard Compact')
Assert-That "table de couverture 0bis dans le format du rapport" ($f -ge 0 -and $c -gt $f)
Assert-That "table de couverture avant le Dashboard Compact" ($c -ge 0 -and $d -gt $c)
if ($c -ge 0 -and $d -gt $c) {
    $Cov = $Prompt.Substring($c, $d - $c)
    $Rows = @($Cov -split "`n" | Where-Object { $_ -match '^\| \d[abc]?\. ' })
    Assert-That "une ligne par source 0bis (8 : census global, machine, workspace, puis 2 a 6)" ($Rows.Count -eq 8)
    foreach ($Name in @('census `global`', 'census des dashboards machine', 'dashboards workspace', 'tool_usage_stats', 'tier PG', 'paroles du user', 'claudish_traffic', 'roosync_messages stats')) {
        Assert-That "ligne de couverture : $Name" (@($Rows | Where-Object { $_.Contains($Name) }).Count -eq 1)
    }
    Assert-That "colonne motif mesure" ($Cov -match 'Motif mesure')
    Assert-That "non appele n'est pas un motif" ($Cov -match "n'est pas un motif")
    Assert-That "source sautee sans motif = rapport incomplet" ($Cov -match 'INCOMPLET')
}

if ($script:Fails -gt 0) { Write-Host "FAILED: $script:Fails assertion(s)" -ForegroundColor Red; exit 1 }
Write-Host "PASSED"
exit 0
