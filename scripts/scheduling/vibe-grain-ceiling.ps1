<#
.SYNOPSIS
    Census des arbres de grain Vibe -- plafond de STOCK du feeder (#5541).

.DESCRIPTION
    Le feeder dispatche des grains Vibe, chacun dans un worktree de campagne.
    Ces arbres occupent le volume D: : le plafond borne le NOMBRE d'arbres de
    grain presents, pas le debit de dispatch.

    Le compte = les arbres de grain dont
      * le worktree existe sur le disque,
      * la PR n'est pas fusionnee (state != MERGED dans le registre),
      * l'arbre a ete cree a partir de la date de reference.

    Date effective de creation d'un arbre = max(date de creation du repertoire,
    date de dispatch notee au registre). Le registre note le dispatch (ecriture
    du payload), qui peut preceder de plusieurs jours la creation reelle de
    l'arbre : ne prendre QUE le dispatch sous-countrait les arbres recents --
    precisement ceux que le plafond doit borner.

    Le registre des grains est `outputs/vibe/landing-ledger.json`, tenu par
    vibe_landing.py (meme organe que la garde d'atterrissage).

    Le feeder NE RETIRE RIEN : la liste des grains fusionnes est rendue pour
    que l'operateur puisse les recycler, avec preuve (PR fusionnee).

    Regle HELD (ai-01, 29/12) : un grain HELD dont la branche est poussee
    (origin porte la branche au meme commit que le HEAD local) et dont l'arbre
    est propre se recycle comme un fusionne -- il ne compte pas au plafond et
    entre dans la liste recyclable avec sa preuve. Branche absente, branche en
    retard sur le HEAD local, ou arbre sale : le grain reste compte.

.PARAMETER LedgerPath
    Chemin du registre des grains (landing-ledger.json).

.PARAMETER From
    Date de reference (UTC) : un arbre cree avant cette date n'est pas compte.
    La date est ecrite en dur dans la configuration du feeder (#5541) --
    « aujourd'hui 00:00Z » remettrait le compte a zero chaque nuit.

.PARAMETER Max
    Plafond d'arbres. Max < 1 eteint le mecanisme (State = 'off').

.PARAMETER CreationProbe
    Sonde de date de creation d'un arbre : { param($path) <datetime UTC> }.
    Par defaut : la date de creation du repertoire. Expose pour le test
    comportemental (une date de creation n'est pas forgeable sur disque).

.EXAMPLE
    Get-GrainTreeCensus -LedgerPath 'D:\dev\roo-extensions\outputs\vibe\landing-ledger.json' -From ([datetime]'2026-12-29') -Max 40
#>

function ConvertTo-GrainTime {
    param([string]$Value)
    if (-not $Value) { return $null }
    $s = $Value.Trim()
    if (-not $s) { return $null }
    try {
        return [datetime]::Parse($s, [cultureinfo]::InvariantCulture, [System.Globalization.DateTimeStyles]::RoundtripKind)
    } catch {
        return $null
    }
}

# Tetes de branches du depot distant, lues en UN appel (le census peut voir
# plusieurs HELD de la meme campagne : un ls-remote par grain couterait une
# requete reseau chacun). Echec (reseau, arbre non-git) = table vide : le
# grain reste compte (fail closed, rien n'est recycle sans preuve lue).
function Get-GrainRemoteHeads {
    param([string]$Worktree)
    $map = @{}
    if (-not $Worktree -or -not (Test-Path -LiteralPath $Worktree)) { return $map }
    $lines = @(git -C $Worktree ls-remote --heads origin 2>$null)
    if ($LASTEXITCODE -ne 0) { return $map }
    foreach ($l in $lines) {
        $t = "$l" -split "`t"
        if ($t.Count -ge 2 -and "$($t[1])" -match '^refs/heads/(.+)$') {
            $map[$Matches[1]] = "$($t[0])".Trim()
        }
    }
    return $map
}

# Preuve de recyclage d'un grain HELD : branche poussee a la tete du HEAD
# local, ET arbre propre. Le reste (arbre sale, branche absente ou en retard)
# n'est PAS une preuve : le grain reste compte.
function Test-GrainHeldRecyclable {
    param(
        [string]$Worktree,
        [string]$Branch,
        [hashtable]$RemoteHeads = $null
    )
    $proof = [pscustomobject]@{ Recyclable = $false; RemoteSha = ''; LocalSha = ''; Reason = '' }
    if (-not $Branch) { $proof.Reason = 'branche inconnue'; return $proof }
    if (-not $Worktree -or -not (Test-Path -LiteralPath $Worktree)) { $proof.Reason = 'arbre absent'; return $proof }
    $dirty = @(git -C $Worktree status --porcelain 2>$null | Where-Object { $_ -and "$_".Trim() })
    if ($LASTEXITCODE -ne 0) { $proof.Reason = 'git status en echec'; return $proof }
    if ($dirty.Count -gt 0) { $proof.Reason = ("arbre sale ({0} entree(s))" -f $dirty.Count); return $proof }
    $local = ("$(git -C $Worktree rev-parse HEAD 2>$null)").Trim()
    if ($LASTEXITCODE -ne 0 -or -not $local) { $proof.Reason = 'HEAD local illisible'; return $proof }
    $proof.LocalSha = $local
    $remote = ''
    if ($null -ne $RemoteHeads) {
        if ($RemoteHeads.ContainsKey($Branch)) { $remote = "$($RemoteHeads[$Branch])".Trim() }
    } else {
        $out = @(git -C $Worktree ls-remote --heads origin ("refs/heads/{0}" -f $Branch) 2>$null)
        if ($out.Count -gt 0) { $remote = ("$($out[0])" -split "`t")[0].Trim() }
    }
    if (-not $remote) { $proof.Reason = ("branche {0} non poussee sur origin" -f $Branch); return $proof }
    $proof.RemoteSha = $remote
    if ($remote -ne $local) {
        $rShort = $remote.Substring(0, [Math]::Min(12, $remote.Length))
        $lShort = $local.Substring(0, [Math]::Min(12, $local.Length))
        $proof.Reason = ("branche poussee a {0}, HEAD local {1} — travail local non pousse" -f $rShort, $lShort)
        return $proof
    }
    $proof.Recyclable = $true
    $proof.Reason = ("branche poussee {0} = HEAD local, arbre propre" -f $proof.RemoteSha.Substring(0, 12))
    return $proof
}

function Get-GrainTreeCensus {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$LedgerPath,
        [datetime]$From = [datetime]::MinValue,
        [int]$Max = 40,
        [scriptblock]$CreationProbe = $null,
        [scriptblock]$HeldProbe = $null
    )

    $result = [pscustomobject]@{
        State   = 'ok'
        Count   = 0
        Max     = $Max
        Merged  = @()
        Held    = 0
        ByState = @{}
        Undated = 0
        Note    = ''
    }

    if ($Max -lt 1) {
        $result.State = 'off'
        $result.Note  = 'plafond eteint (Max < 1)'
        return $result
    }
    if (-not (Test-Path -LiteralPath $LedgerPath)) {
        # Aucun registre = aucun grain enregistre sur ce poste : le compte est
        # 0, le plafond ne mord pas. Seul un registre PRESENT mais illisible est
        # aveugle (des grains sont enregistres, on ne les voit pas).
        $result.State = 'ok'
        $result.Count = 0
        $result.Note  = "registre des grains absent ($LedgerPath) — aucun grain enregistre"
        return $result
    }
    $raw = $null
    try { $raw = [System.IO.File]::ReadAllText($LedgerPath) } catch { $raw = $null }
    if ([string]::IsNullOrWhiteSpace($raw)) {
        $result.State = 'blind'
        $result.Note  = "registre des grains illisible : $LedgerPath"
        return $result
    }
    $led = $null
    try { $led = $raw | ConvertFrom-Json } catch { $led = $null }
    if (-not $led -or -not $led.PSObject.Properties['grains']) {
        $result.State = 'blind'
        $result.Note  = "registre des grains sans table de grains : $LedgerPath"
        return $result
    }

    if (-not $CreationProbe) {
        $CreationProbe = {
            param($path)
            try { return (Get-Item -LiteralPath $path -Force).CreationTimeUtc } catch { return [datetime]::MinValue }
        }
    }

    $count = 0
    $undated = 0
    $heldRecycled = 0
    $remoteHeads = $null
    $byState = @{}
    $merged = New-Object System.Collections.ArrayList
    foreach ($prop in $led.grains.PSObject.Properties) {
        $e = $prop.Value
        if (-not $e) { continue }
        $wt = ''
        if ($e.PSObject.Properties['worktree']) { $wt = "$($e.worktree)" }
        if (-not $wt) { continue }
        if (-not (Test-Path -LiteralPath $wt)) { continue }

        $state = ''
        if ($e.PSObject.Properties['state']) { $state = "$($e.state)" }
        $dispatched = ''
        if ($e.PSObject.Properties['dispatched']) { $dispatched = "$($e.dispatched)" }
        $branch = ''
        if ($e.PSObject.Properties['branch']) { $branch = "$($e.branch)" }

        if ($state -eq 'MERGED') {
            # Arbre fusionne : il ne compte pas au plafond (la PR est partie),
            # mais il reste recyclable -- avec preuve. Liste rendue plus bas,
            # la plus ancienne d'abord.
            $null = $merged.Add([pscustomobject]@{
                Id         = $prop.Name
                Worktree   = $wt
                Dispatched = $dispatched
                State      = 'MERGED'
                Proof      = 'PR fusionnee'
            })
            continue
        }

        $created = [datetime]::MinValue
        try { $created = & $CreationProbe $wt } catch { $created = [datetime]::MinValue }
        $disp = ConvertTo-GrainTime -Value $dispatched
        if ($created -and $created -gt [datetime]::MinValue) {
            if ($disp -and $disp -gt $created) { $created = $disp }
        } else {
            $created = $disp
        }
        if ($null -eq $created) { $created = [datetime]::MinValue }
        # Date illisible (ni date de creation, ni dispatch) : l'arbre EST present
        # sur le disque, il compte au plafond. Le perdre de vue serait pire que
        # le compter (review ai-01 du 29/12 : « un arbre dont la date est
        # illisible doit compter »).
        $inWindow = ($created -le [datetime]::MinValue) -or ($created -ge $From)
        if (-not $inWindow) { continue }

        # Regle HELD (ai-01, 29/12) : branche poussee + arbre propre = recycle
        # comme un fusionne, avec preuve. Le test n'est fait que sur les grains
        # qui compteraient (fenetre ou date illisible) : un HELD hors fenetre
        # n'entre dans aucun compte.
        if ($state -eq 'HELD') {
            $hp = $null
            try {
                if ($HeldProbe) {
                    $hp = & $HeldProbe $wt $branch
                } else {
                    # Les tetes distantes sont lues une fois pour tout le census.
                    if ($null -eq $remoteHeads) { $remoteHeads = Get-GrainRemoteHeads -Worktree $wt }
                    $hp = Test-GrainHeldRecyclable -Worktree $wt -Branch $branch -RemoteHeads $remoteHeads
                }
            } catch { $hp = $null }
            if ($hp -and $hp.Recyclable) {
                $heldRecycled++
                $null = $merged.Add([pscustomobject]@{
                    Id         = $prop.Name
                    Worktree   = $wt
                    Dispatched = $dispatched
                    State      = 'HELD'
                    Proof      = "$($hp.Reason)"
                })
                continue
            }
        }

        $count++
        if ($created -le [datetime]::MinValue) { $undated++ }
        $key = $state
        if (-not $byState.ContainsKey($key)) { $byState[$key] = 0 }
        $byState[$key]++
    }

    $result.Count = $count
    $result.Undated = $undated
    $result.Held = $heldRecycled
    $result.ByState = $byState
    # Les plus anciens d'abord : un grain sans date de dispatch passe en fin.
    $result.Merged = @($merged | Sort-Object -Property @{ Expression = { if ($_.Dispatched) { $_.Dispatched } else { '9999' } } }, Id)
    if ($count -ge $Max) {
        $result.State = 'at-cap'
        $result.Note  = "$count/$Max arbre(s) de grain present(s), PR non fusionnee, crees depuis la date de reference"
    }
    return $result
}
