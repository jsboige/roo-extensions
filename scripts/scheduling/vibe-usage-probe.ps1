<#
.SYNOPSIS
    One read of the Vibe plan (`/usage` of the client), for a tick that must not wait.

.DESCRIPTION
    The tick asks the client for its plan when its last reading has aged out. Under load the
    client takes minutes to answer (28/12: the 09:36Z passage ran 17 min, and the passage after
    it was REFUSED because the task was still running), and a tick that waits delays every
    launch. This helper asks the same question OUT of the tick's way: it writes `plan.json` in
    the state directory when it gets an answer, and logs what it got otherwise.

    It decides nothing. The next tick reads `plan.json` and applies the gate; this helper only
    refreshes the number it will read.

    Exit codes: 0 = a reading was written; 1 = the client did not answer.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts/scheduling/vibe-usage-probe.ps1 `
        -Python C:\Python\python.exe -AcpDriver .\vibe-acp-driver.py `
        -CoursIA D:\dev\CoursIA-vibe-runtime -StateDir D:\dev\roo-extensions\outputs\vibe\nbcoder-prod
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Python,
    [Parameter(Mandatory = $true)][string]$AcpDriver,
    [Parameter(Mandatory = $true)][string]$CoursIA,
    [Parameter(Mandatory = $true)][string]$StateDir,
    [int]$Timeout = 90,
    [int]$Attempts = 2,
    [int]$RetryPauseS = 15
)
$ErrorActionPreference = 'Continue'
$log = "$StateDir/usage-probe.log"

function Write-Probe([string]$Text) {
    $line = "$([DateTime]::UtcNow.ToString('HH:mm:ssZ')) $Text"
    [System.IO.File]::AppendAllText($log, "$line`n", [System.Text.UTF8Encoding]::new($false))
}

for ($attempt = 1; $attempt -le [Math]::Max(1, $Attempts); $attempt++) {
    $raw = (& $Python -X utf8 $AcpDriver --cwd $CoursIA --prompt '/usage' --timeout $Timeout 2>&1 | Out-String)
    if ($raw -match 'plan:\s*(\d+)\s*%') {
        $pct = [int]$Matches[1]
        $payload = '{"pct":' + $pct + ',"epoch":' + [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() + '}'
        [System.IO.File]::WriteAllText("$StateDir/plan.json", $payload, [System.Text.UTF8Encoding]::new($false))
        Write-Probe "plan $pct % written"
        exit 0
    }
    $flat = ($raw -replace '\s+', ' ').Trim()
    if ($flat.Length -gt 200) { $flat = $flat.Substring(0, 200) }
    Write-Probe "attempt $attempt/$Attempts unreadable: $flat"
    if ($attempt -lt $Attempts) { Start-Sleep -Seconds $RetryPauseS }
}
exit 1
