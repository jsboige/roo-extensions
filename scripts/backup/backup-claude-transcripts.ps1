#requires -Version 5.1
<#
.SYNOPSIS
  Append-only off-site archiving of Claude Code conversation transcripts.

.DESCRIPTION
  Claude Code stores every session as a JSONL transcript under
  ~/.claude/projects/<project>/<sessionId>.jsonl. These are the only complete
  record of what the fleet agents actually did: the RooSync task-archive on
  GDrive covers Roo tasks ONLY (measured 2026-08-28: 7648 archives, 100%
  source=roo, zero Claude Code), and the Qdrant semantic index holds chunks,
  not originals.

  Worse, Claude Code prunes those transcripts on its own: absent an explicit
  cleanupPeriodDays in ~/.claude/settings.json it deletes anything older than
  30 days, at every session start, silently. On myia-ai-01 that had emptied 387
  of 484 project directories before anyone noticed.

  This script does two things, in this order:

    1. SELF-HEALS the retention setting (the guard that was missing), so the
       deletion cannot resume behind our back.
    2. Archives every new-or-changed transcript into a run-stamped .7z, verifies
       it with "7z t", copies it to Google Drive, and records a manifest that
       makes fleet coverage checkable at a glance.

  Modelled on the claudish scripts/compress-captures.ps1 job, with one
  deliberate inversion: compress-captures DELETES the loose originals once
  archived, because captures are disposable. Transcripts are not. This script
  NEVER deletes, moves or rewrites anything under the projects directory.
  Archives accumulate; later runs win on extraction order.

.PARAMETER ProjectsDir
  Root holding the per-project transcript directories.

.PARAMETER ArchiveDir
  Local archive destination. Default: <ProjectsDir>\..\transcript-archive.

.PARAMETER GDriveDir
  Off-site destination on the mounted Google Drive. Empty = local only.

.PARAMETER SevenZip
  Path to 7z.exe. Auto-detected from PATH and the usual install locations.

.PARAMETER DictSizeMB
  LZMA2 dictionary size in MB. Default 32. Memory ceiling of the encoder
  scales with this (measured 2026-11-18, 7-Zip 26.03, 325 MB transcript
  corpus): peak commit 371 MB at 32m vs 1349 MB at 128m per encoder.

.PARAMETER Threads
  LZMA2 thread budget. Default 2. NEVER use "on" for this unattended job:
  -mmt=on spawns one match-finder per chunk-encoder scaled to machine cores
  (measured: 32m x mmt=on on 8 cores = 1750 MB; extrapolated 128m x mmt=on
  on 12-16 cores = 16-17 GB, matching the 16.8 GB commit that starved
  myia-po-2023 on 2026-11-18). With 2 threads the commit is dict-bound and
  machine-independent, and compression speed still roughly doubles vs 1.

.PARAMETER MinRetentionDays
  Floor enforced on cleanupPeriodDays. Below it (or absent), the setting is
  rewritten to 36500 and the event is logged as a repair.

.OUTPUTS
  Exit 0 = ok · 2 = precondition (projects dir, 7z) · 3 = compression ou
  verification 7z echouee (etat non avance) · 4 = archive locale faite mais
  destination hors-site injoignable : la machine n'apparaitra dans aucun
  listing flotte tant que -GDriveDir n'est pas corrige. Comme pour 3, l'etat
  n'est PAS avance quand un hors-site est configure et que l'expedition
  echoue - le delta reste dans le perimetre et la course suivante re-archive
  puis retente. Sans -GDriveDir il n'y a rien a expedier et l'etat avance.

.PARAMETER SkipRetentionGuard
  Do not touch settings.json. For dry inspection only; leaves the leak open.

.PARAMETER PurgeDays
  0 (default) = Claude Code's own purge stays OFF (cleanupPeriodDays 36500).
  N > 0 = the purge runs at N days, but ONLY behind a coverage proof (#5084):
  every run first SUSPENDS it (cleanupPeriodDays -> 36500), and re-arms it to
  N at the end only if the whole delta was archived, verified and shipped -
  state.json then attests that the current version of every transcript sits
  in a verified off-site archive. A run that fails (7z, off-site unreachable,
  time limit, machine off) therefore leaves the purge OFF. That is the failure
  of summer 2026 made structurally impossible: purge active while the archive
  was broken. A machine with no off-site destination never arms it.

.NOTES
  Schedule it the way the claudish compaction job is scheduled (interactive
  user, StartWhenAvailable so a missed run catches up), at 04:41 - offset from
  the claudish 04:17 slot so the two jobs do not contend for the same GDrive
  upload window. See docs/harness/reference/claude-transcript-archiving.md for
  the exact Register-ScheduledTask block and the fleet rollout.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
  [string]$ProjectsDir      = (Join-Path $env:USERPROFILE ".claude\projects"),
  [string]$ArchiveDir       = "",
  [string]$GDriveDir        = "G:\Mon Drive\Backups-Cloud\claude-transcripts",
  [string]$SevenZip         = "",
  [int]   $DictSizeMB       = 32,
  [int]   $Threads          = 2,
  [int]   $MinRetentionDays = 3650,
  [switch]$SkipRetentionGuard,
  [ValidateRange(0, 36500)]
  [int]   $PurgeDays        = 0
)

$ErrorActionPreference = "Stop"
$machine = $env:COMPUTERNAME.ToLower()
if (-not $ArchiveDir) { $ArchiveDir = Join-Path (Split-Path $ProjectsDir -Parent) "transcript-archive" }
$stateFile = Join-Path $ArchiveDir "state.json"
$settingsPath = Join-Path $env:USERPROFILE ".claude\settings.json"
$logFile   = Join-Path $ArchiveDir "archive.log"

function Log([string]$msg) {
  $line = "{0:yyyy-MM-ddTHH:mm:ssZ} {1}" -f (Get-Date).ToUniversalTime(), $msg
  Write-Host $line
  try { Add-Content -LiteralPath $logFile -Value $line -Encoding utf8 } catch {}
}

function Write-SettingsAtomic($json) {
  $tempPath = "$settingsPath.$([guid]::NewGuid().ToString('N')).tmp"
  [System.IO.File]::WriteAllText($tempPath, ($json | ConvertTo-Json -Depth 100), (New-Object System.Text.UTF8Encoding($false)))
  # [NullString]::Value, not $null: PowerShell turns $null into "" for a .NET string
  # argument, and File.Replace rejects "" as a path. Null = no backup file left behind.
  [System.IO.File]::Replace($tempPath, $settingsPath, [NullString]::Value)
}

function Resolve-SevenZip([string]$hint) {
  if ($hint -and (Test-Path -LiteralPath $hint)) { return $hint }
  $cmd = Get-Command 7z.exe -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  $cands = @(
    "D:\Apps\PortableApps\7-ZipPortable\App\7-Zip64\7z.exe",
    (Join-Path $env:ProgramFiles "7-Zip\7z.exe"),
    (Join-Path ${env:ProgramFiles(x86)} "7-Zip\7z.exe"),
    # chocolatey's 7z package ships tools\7z.exe and installs no bin\ shim, so
    # PATH resolution misses it even though the bin dir is on PATH (measured on
    # myia-po-2025, 2026-09-25: the only 7z on that machine lives here).
    (Join-Path $env:ProgramData "chocolatey\tools\7z.exe"))
  foreach ($c in $cands) { if ($c -and (Test-Path -LiteralPath $c)) { return $c } }
  return $null
}

# --- 1. retention guard: the leak this whole script exists because of --------
$retentionState = "skipped"
if (-not $SkipRetentionGuard) {
  if (-not (Test-Path -LiteralPath $settingsPath)) {
    Log "WARN retention: $settingsPath absent - Claude Code will prune at its 30-day default"
    $retentionState = "settings-missing"
  } else {
    try {
      $json = Get-Content -LiteralPath $settingsPath -Raw -Encoding UTF8 | ConvertFrom-Json
      $cur  = $json.PSObject.Properties["cleanupPeriodDays"]
      $val  = if ($cur) { [int]$cur.Value } else { -1 }
      if ($PurgeDays -gt 0 -and $val -eq $PurgeDays) {
        # Armed by the previous healthy run. Suspend it for the length of THIS
        # run: if the run dies (7z, time limit, machine off), the purge stays OFF.
        # The arming step below re-arms it only once this run proved coverage.
        if ($PSCmdlet.ShouldProcess($settingsPath, "suspend purge: cleanupPeriodDays $val -> 36500")) {
          $json.cleanupPeriodDays = 36500
          Write-SettingsAtomic $json
          Log "SUSPEND purge for this run: cleanupPeriodDays $val -> 36500"
          $retentionState = "suspended-$val"
        }
      } elseif ($val -lt $MinRetentionDays) {
        $shown = if ($val -lt 0) { "<absent>" } else { "$val" }
        if ($PSCmdlet.ShouldProcess($settingsPath, "set cleanupPeriodDays $shown -> 36500")) {
          Copy-Item $settingsPath "$settingsPath.bak-retention-$(Get-Date -Format yyyyMMdd-HHmmss)" -Force
          if ($cur) { $json.cleanupPeriodDays = 36500 }
          else { $json | Add-Member -NotePropertyName cleanupPeriodDays -NotePropertyValue 36500 }
          Write-SettingsAtomic $json
          # Under -PurgeDays, a value below the floor may come from another run's
          # -PurgeDays (task edited) or from a hand edit: the script cannot tell which,
          # so it says both instead of calling it a leak.
          $cause = if ($PurgeDays -gt 0 -and $val -gt 0) { "$shown is not this run's -PurgeDays ${PurgeDays}: another run's purge, or set by hand" } else { "transcripts were being deleted" }
          Log "REPAIR retention: cleanupPeriodDays $shown -> 36500 ($cause)"
          $retentionState = "repaired-from-$shown"
        }
      } else {
        $retentionState = "ok-$val"
      }
    } catch { Log "WARN retention: could not read/patch settings.json - $($_.Exception.Message)"; $retentionState = "error" }
  }
}

# --- 0. preconditions --------------------------------------------------------
if (-not (Test-Path -LiteralPath $ProjectsDir)) { Write-Host "FATAL: projects dir not found: $ProjectsDir"; exit 2 }
if (-not (Test-Path -LiteralPath $ArchiveDir))  { New-Item -ItemType Directory -Path $ArchiveDir -Force | Out-Null }
$SevenZip = Resolve-SevenZip $SevenZip
if (-not $SevenZip) { Log "FATAL: 7z.exe not found (PATH, D:\Apps\PortableApps, Program Files, chocolatey\tools) - pass -SevenZip <path> to point at one"; exit 2 }
$offsiteUnreachable = $false
if ($GDriveDir) {
  # Une destination hors-site injoignable ne se voit PAS a distance : la machine
  # disparait simplement du listing flotte, ce qui est indiscernable d'un job
  # jamais installe. Le seul signal possible est donc LOCAL - d'ou le code de
  # sortie 4 en fin de script. Constate par myia-web1 sur #3294 : le defaut par
  # defaut vise G:\, qui n'existe pas sur toutes les machines.
  $offsiteRoot = [System.IO.Path]::GetPathRoot($GDriveDir)
  if ($offsiteRoot -and -not (Test-Path -LiteralPath $offsiteRoot)) { $offsiteUnreachable = $true }
}
Log "START machine=$machine projects=$ProjectsDir archive=$ArchiveDir 7z=$SevenZip"
if ($offsiteUnreachable) { Log "OFFSITE-UNREACHABLE $GDriveDir - archivage LOCAL seul; passer -GDriveDir au chemin reel de cette machine" }

# --- 2. what changed since the last run --------------------------------------
$state = @{}
if (Test-Path -LiteralPath $stateFile) {
  try {
    (Get-Content -LiteralPath $stateFile -Raw | ConvertFrom-Json).PSObject.Properties |
      ForEach-Object { $state[$_.Name] = $_.Value }
  } catch { Log "WARN state.json unreadable, treating as first run" }
}

$enumerationErrors = @()
$all = @(Get-ChildItem -LiteralPath $ProjectsDir -Recurse -Filter *.jsonl -File -ErrorAction SilentlyContinue -ErrorVariable +enumerationErrors)
if ($enumerationErrors.Count -gt 0) { Log "WARN enumeration errors: $($enumerationErrors.Count)" }
if ($all.Count -eq 0) { Log "nothing to do (0 transcripts)"; Log "END"; exit 0 }

$base    = (Resolve-Path -LiteralPath $ProjectsDir).Path.TrimEnd("\") + "\"
$changed = New-Object System.Collections.ArrayList
foreach ($f in $all) {
  $rel = $f.FullName.Substring($base.Length)
  $sig = "{0}:{1}" -f $f.Length, $f.LastWriteTimeUtc.Ticks
  if ($state["__offsite"] -ne $GDriveDir -or $state[$rel] -ne $sig) { [void]$changed.Add([pscustomobject]@{ Rel = $rel; Sig = $sig; Len = $f.Length }) }
}

$sorted     = $all | Sort-Object LastWriteTimeUtc
$oldest     = $sorted[0].LastWriteTimeUtc
$newest     = $sorted[-1].LastWriteTimeUtc
$totalBytes = ($all | Measure-Object -Property Length -Sum).Sum
Log ("tracked={0} changed={1} oldest={2:yyyy-MM-dd} newest={3:yyyy-MM-dd} local={4:N1} MB retention={5}" -f `
      $all.Count, $changed.Count, $oldest, $newest, ($totalBytes / 1MB), $retentionState)

# --- 3. archive the delta, verify, ship --------------------------------------
$stamp       = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHHmmssZ")
$archiveName = "transcripts-$machine-$stamp.7z"
$archivePath = Join-Path $ArchiveDir $archiveName
$shipped     = $false
$stateAdvanced = $false

if ($changed.Count -gt 0) {
  if ($PSCmdlet.ShouldProcess("$($changed.Count) transcripts", "7z -> $archiveName then copy to GDrive")) {
    $listFile = Join-Path $env:TEMP ("claude-transcripts-$stamp-{0}.lst" -f $PID)
    [System.IO.File]::WriteAllLines($listFile, ($changed | ForEach-Object { $_.Rel }), (New-Object System.Text.UTF8Encoding($false)))
    Push-Location -LiteralPath $ProjectsDir
    try {
      # LZMA2 with a BOUNDED memory profile. Transcripts repeat their system
      # prompts and prefixes, so they compress ~20:1 even at -md=32m; the old
      # -md=128m -mmt=on pair made the encoder's commit scale with machine
      # core count (measured 16.8 GB on a 12-16-core box, 4th near-famine on
      # myia-po-2023, 2026-11-18). Defaults 32m x 2 threads = 378 MB peak,
      # +2.7% archive size vs 128m x 1 thread, ~2.3x faster than 1 thread
      # (measured, 7-Zip 26.03). Tune per machine via -DictSizeMB/-Threads.
      # NB: no "--" here. 7-Zip treats "--" as end-of-switches for @listfile
      # too, which would make it read the list as a literal filename - the
      # exact failure this script hit on its first run.
      # NB: the -md/-mmt switches are precomputed variables, NOT inline
      # "-md=$($DictSizeMB)m" tokens: in PS 5.1 argument mode the trailing
      # "m" after the subexpression splits off as its own argv token, and
      # 7z then reads it as the archive name (measured 2026-11-18).
      $mdSwitch = "-md=$($DictSizeMB)m"
      $mtSwitch = "-mmt=$Threads"
      & $SevenZip a -t7z -m0=lzma2 -mx=9 $mdSwitch -mfb=273 $mtSwitch -bso0 -bsp0 "$archivePath" "@$listFile" | Out-Null
      $addRc = $LASTEXITCODE
      & $SevenZip t -bso0 -bsp0 "$archivePath" | Out-Null
      $testRc = $LASTEXITCODE
    } finally {
      Pop-Location
      Remove-Item -LiteralPath $listFile -Force -ErrorAction SilentlyContinue
    }

    if ($addRc -ne 0 -or $testRc -ne 0 -or -not (Test-Path -LiteralPath $archivePath)) {
      Log "FATAL 7z failed (add=$addRc verify=$testRc) - partial archive discarded, state NOT advanced, nothing lost"
      Remove-Item -LiteralPath $archivePath -Force -ErrorAction SilentlyContinue
      exit 3
    }
    $aLen = (Get-Item -LiteralPath $archivePath).Length
    Log ("archived {0} transcripts -> {1} ({2:N1} MB, verified)" -f $changed.Count, $archiveName, ($aLen / 1MB))

    if ($GDriveDir) {
      try {
        $dst = Join-Path $GDriveDir $machine
        if (-not (Test-Path -LiteralPath $dst)) { New-Item -ItemType Directory -Path $dst -Force | Out-Null }
        $remote = Join-Path $dst $archiveName
        Copy-Item -LiteralPath $archivePath -Destination $remote -Force
        $localHash = (Get-FileHash -LiteralPath $archivePath -Algorithm SHA256).Hash
        $remoteHash = (Get-FileHash -LiteralPath $remote -Algorithm SHA256).Hash
        if ($remoteHash -ne $localHash) {
          Log "WARN GDrive copy SHA-256 mismatch - kept local, will retry next run"
          $offsiteUnreachable = $true
        }
        else { $shipped = $true; Log "shipped -> $remote" }
      } catch {
        Log "WARN GDrive copy failed: $($_.Exception.Message) - archive kept locally"
        $offsiteUnreachable = $true
      }
    }

    # Advance state only once the delta is SAFE: archived locally AND shipped when a
    # hors-site is configured. Advancing after a failed copy would drop these files
    # from $changed on the next run - the local archive would then sit there forever
    # and the "will retry next run" logged above would be a promise nothing keeps.
    # Nothing re-walks local archives, so the state file IS the retry mechanism.
    # With no hors-site configured there is nothing to ship, so a verified local
    # archive is the whole job and the state must advance (a local-only machine must
    # not re-archive the same delta on every run).
    if ((-not $GDriveDir) -or $shipped) {
      foreach ($c in $changed) { $state[$c.Rel] = $c.Sig }
      $state["__offsite"] = if ($shipped -and $enumerationErrors.Count -eq 0) { $GDriveDir } else { "" }
      [System.IO.File]::WriteAllText($stateFile, ($state | ConvertTo-Json -Depth 4), (New-Object System.Text.UTF8Encoding($false)))
      $stateAdvanced = $true
    }
    else {
      Log "state NOT advanced - delta stays in scope so the next run re-archives it and retries the off-site copy"
    }
  }
} else {
  Log "no change since last run - no archive produced"
}

# --- 3b. purge arming: the purge only ever runs behind a coverage proof ------
$purgeState = "off"
if ($PurgeDays -gt 0) {
  $purgeState = "suspended"
  $why = $null
  if ($SkipRetentionGuard) { $why = "retention guard skipped" }
  elseif ($retentionState -in @("settings-missing", "error")) { $why = "settings.json $retentionState" }
  elseif ($enumerationErrors.Count -gt 0) { $why = "enumeration errors: $($enumerationErrors.Count)" }
  elseif (-not $GDriveDir) { $why = "no off-site destination" }
  elseif ($offsiteUnreachable) { $why = "off-site unreachable" }
  elseif ($changed.Count -gt 0 -and -not $stateAdvanced) { $why = "delta not archived and shipped" }
  if (-not $why) { $purgeState = "armed-$PurgeDays" }
}

# --- 4. manifest: what makes coverage checkable instead of assumed -----------
$manifest = [ordered]@{
  machine            = $machine
  generatedAt        = (Get-Date).ToUniversalTime().ToString("o")
  retention          = $retentionState
  transcriptsTracked = $all.Count
  archivedThisRun    = $changed.Count
  oldestTranscript   = $oldest.ToString("yyyy-MM-dd")
  newestTranscript   = $newest.ToString("yyyy-MM-dd")
  localBytes         = $totalBytes
  lastArchive        = $(if ($changed.Count -gt 0) { $archiveName } else { $null })
  shippedOffsite     = $shipped
  purge              = $purgeState
}
$mJson = $manifest | ConvertTo-Json -Depth 4
$localManifest = Join-Path $ArchiveDir "manifest.json"
# -WhatIf writes no manifest: a dry run's view must not replace the fleet's record
# (the off-site copy is what the fleet listing reads), nor announce an arming that
# step 5 will not perform.
if ($PSCmdlet.ShouldProcess($localManifest, "write manifest (purge=$purgeState)")) {
  [System.IO.File]::WriteAllText($localManifest, $mJson, (New-Object System.Text.UTF8Encoding($false)))
  if ($GDriveDir) {
    try {
      $dst = Join-Path $GDriveDir $machine
      if (-not (Test-Path -LiteralPath $dst)) { New-Item -ItemType Directory -Path $dst -Force | Out-Null }
      [System.IO.File]::WriteAllText((Join-Path $dst "manifest.json"), $mJson, (New-Object System.Text.UTF8Encoding($false)))
    } catch {
      Log "WARN manifest not shipped: $($_.Exception.Message)"
      $offsiteUnreachable = $true
      if ($purgeState -like "armed-*") {
        # Step 5 refuses to arm on an unreachable off-site: the local manifest
        # must not keep announcing an arming this run will not perform.
        $why = "off-site unreachable"
        $purgeState = "suspended"
        $manifest.purge = $purgeState
        [System.IO.File]::WriteAllText($localManifest, ($manifest | ConvertTo-Json -Depth 4), (New-Object System.Text.UTF8Encoding($false)))
      }
    }
  }
} else {
  # Declined (-WhatIf, or "no" under -Confirm): the manifest on file is not this
  # run's, so step 5 must not arm on it.
  Log "manifest not written (would say purge=$purgeState)"
  if ($purgeState -like "armed-*") { $why = "manifest not written" }
}

# --- 5. arm last: only after the manifest (local + off-site) is written ------
if ($PurgeDays -gt 0) {
  if ($offsiteUnreachable -and -not $why) { $why = "off-site unreachable" }
  if ($why) {
    Log "purge NOT armed: $why - cleanupPeriodDays stays 36500"
  } elseif ($PSCmdlet.ShouldProcess($settingsPath, "arm purge: cleanupPeriodDays -> $PurgeDays")) {
    try {
      $json = Get-Content -LiteralPath $settingsPath -Raw -Encoding UTF8 | ConvertFrom-Json
      if ($json.PSObject.Properties["cleanupPeriodDays"]) { $json.cleanupPeriodDays = $PurgeDays }
      else { $json | Add-Member -NotePropertyName cleanupPeriodDays -NotePropertyValue $PurgeDays }
      Write-SettingsAtomic $json
      Log "ARM purge: cleanupPeriodDays -> $PurgeDays (current version of every transcript is in a verified, shipped archive)"
    } catch { Log "WARN purge NOT armed: could not patch settings.json - $($_.Exception.Message)" }
  }
}

Log "END"
if ($offsiteUnreachable) {
  # L'archive locale est faite et verifiee : rien n'est perdu. Mais cette machine
  # n'apparaitra dans AUCUN listing flotte, et un exit 0 la ferait passer pour saine.
  Log "EXIT 4 offsite destination unreachable - local archive intact, machine ABSENTE du listing flotte"
  exit 4
}
