<#
.SYNOPSIS
Verdict de recevabilité d'une issue au vu de ses derniers commentaires (#5155).

.DESCRIPTION
La boucle de commentaires de start-claude-worker.ps1 (dispatch GitHub) a été
extraite ici pour être testable : le module est sans état, sans E/S et sans
dépendance externe.

Pourquoi (#5155) : la boucle journalisait « éligible » AU MOMENT où elle lisait
un marqueur ancien, c'est-à-dire AVANT d'avoir lu les commentaires suivants.
Un [CLAIMED] récent d'une autre lane, ou un [DISPATCH] vers une autre machine,
venait alors écarter l'issue quelques lignes plus bas — le journal annonçait un
dispatch qui n'existait pas (4 lignes relevées dans le journal du 05/12).

Ici, le module ne dit plus « éligible » : il renvoie le verdict ET les marqueurs
à journaliser, le verdict d'éligibilité n'étant écrit qu'une fois, par l'appelant,
après les gates du worker et la prise du claim.

Le contrat des commentaires est inchangé : une suite de commentaires dans l'ordre
chronologique, oldest-first, avec l'âge déjà calculé par l'appelant.

.PARAMETER Comments
Suite @{ body = <texte>; ageHours = <nombre ou $null> } — l'âge est calculé par
l'appelant (ConvertTo-UtcDateTime du worker, piège culture #2958), le module ne
rejoue aucun parsing de date.

.PARAMETER MachineId
Identifiant machine (ex. myia-web2) — sert à reconnaître un [DISPATCH] qui vise
cette machine.

.PARAMETER IssueNumber
Numéro de l'issue — utilisé dans le texte du verdict.

.EXAMPLE
. .\issue-dispatch-verdict.ps1
$v = Get-IssueCommentVerdict -Comments $comments -MachineId 'myia-web2' -IssueNumber 5155
$v.Eligible        # $true si les commentaires n'écartent pas l'issue
$v.Notes           # lignes de marqueur à journaliser (jamais « éligible »)

.NOTES
Utilisé par start-claude-worker.ps1. Testé par
scripts/testing/unit/worker-dispatch-verdict.Tests.ps1 (job CI `unit-pester`).
#>

function Get-IssueCommentVerdict {
    <#
    .SYNOPSIS
    Décide si les derniers commentaires d'une issue la laissent éligible au dispatch.

    .DESCRIPTION
    Trois bornes d'âge, identiques à celles du worker avant #5155 :
      - [RESULT] de plus de 24 h  : le marqueur n'écarte plus l'issue ;
      - [RESULT] de moins de 24 h : issue déjà traitée récemment -> écartée ;
      - [CLAIMED] de plus de 6 h   : le claimant est présumé mort -> n'écarte pas ;
      - [CLAIMED] de moins de 6 h  : claim actif -> écartée ;
      - [DISPATCH] vers cette machine (ou All/Any) : la machine est visée ;
      - [DISPATCH] vers une autre machine : écartée.

    Un âge inconnu ($null) n'est jamais « assez vieux » : il écarte l'issue
    (fail-closed), comme avant #5155.

    Rationale conservée de la boucle d'origine (#1980, c.145) : [CLAIMED] est
    toujours posté AVANT [RESULT] dans le flux chronologique ; un `break`
    inconditionnel sur [CLAIMED] court-circuitait donc entièrement le contrôle
    d'âge du [RESULT] — la branche [RESULT] n'était jamais atteinte. Les bornes
    6h / 24h sont celles de Test-IssueAlreadyProcessed : un claim de plus de
    6 h signifie que l'agent qui l'a pris est présumé mort.

    Le mot « éligible » n'apparaît QUE dans VerdictLine, et VerdictLine n'est
    renseigné que si les commentaires n'écartent pas l'issue. Les autres gates
    du worker (machine, exécution, locks, claim) restent à vérifier par
    l'appelant : VerdictLine ne les couvre pas.

    #>
    param(
        [object[]]$Comments = @(),
        [string]$MachineId = '',
        [int]$IssueNumber = 0
    )

    $dispatchedToOther = $false
    $dispatchedToMe = $false
    $notes = @()

    # #5708: un run arrêté par la limite interne de temps laisse un marqueur
    # [RESUME] qui nomme la lane qui détient la branche préservée (branche
    # LOCALE, jamais poussée). Cette lane doit pouvoir reprendre l'issue à son
    # prochain run ; aucune autre lane ne doit la prendre (la branche n'existe
    # que sur ce poste). Le pré-scan est nécessaire : le [CLAIMED] du run
    # interrompu est PLUS ANCIEN que le [RESULT] de fin de phase, donc une
    # simple lecture « au fil des commentaires » s'arrêterait sur le claim et
    # n'atteindrait jamais le marqueur de reprise.
    $resumeAt = -1   # position of the LAST marker of this lane; comments run oldest first
    if ($MachineId) {
        for ($i = 0; $i -lt @($Comments).Count; $i++) {
            $body = [string]@($Comments)[$i].body
            if ($body -match '\[RESUME\]' -and $body -match [regex]::Escape($MachineId)) { $resumeAt = $i }
        }
    }
    $resumeForMe = $resumeAt -ge 0

    $position = -1
    foreach ($comment in @($Comments)) {
        $position++
        if ($null -eq $comment) { continue }

        $body = [string]$comment.body
        $ageHours = $comment.ageHours

        if ($body -match "\[RESULT\]") {
            if ($resumeForMe -and $body -match '\[RESUME\]') {
                # Verdict d'interruption par la limite de temps : ce n'est pas une
                # issue traitée, c'est une issue à reprendre par SA lane.
                $notes += "[RESULT] interruption par la limite de temps (#5708) : reprise réservée à la lane $MachineId, l'issue n'est pas écartée"
                continue
            }
            if ($null -ne $ageHours -and $ageHours -gt 24) {
                $notes += "[RESULT] >24h ($([Math]::Round($ageHours,1))h), n'écarte plus l'issue (#1980 bornage)"
            } else {
                $dispatchedToOther = $true  # Already completed recently
                break
            }
        }
        elseif ($body -match "\[CLAIMED\]") {
            if ($position -lt $resumeAt -and $body -match [regex]::Escape($MachineId)) {
                # Claim de la lane qui détient la reprise : il ne doit pas barrer
                # la route à cette lane (c'est son propre claim, pas celui d'une autre).
                # Seulement s'il PRÉCÈDE le marqueur : posé après, c'est une autre session
                # de cette machine (lane interactive) qui a pris l'issue, et il tient.
                $notes += "[CLAIMED] de la lane $MachineId : la reprise (#5708) reste possible"
                continue
            }
            if ($null -ne $ageHours -and $ageHours -gt 6) {
                $notes += "[CLAIMED] >6h ($([Math]::Round($ageHours,1))h), claimant présumé mort (#1980 bornage)"
                # do not break, do not flag dispatched-to-other — fall through to [DISPATCH] check
            } else {
                $dispatchedToOther = $true  # Active claim within 6h
                break
            }
        }
        elseif ($body -match "\[DISPATCH\]\s*$MachineId") {
            $dispatchedToMe = $true
        }
        elseif ($body -match "\[DISPATCH\]\s*(All|Any)") {
            $dispatchedToMe = $true  # Available to any
        }
        elseif ($body -match "\[DISPATCH\]") {
            $dispatchedToOther = $true  # Dispatched to another machine
        }
    }

    # Écartée par les commentaires ET pas visée : c'est le seul cas où le
    # worker saute l'issue (dispatchée/claimée ailleurs).
    $eligible = (-not $dispatchedToOther) -or $dispatchedToMe

    $verdictLine = $null
    if ($eligible) {
        $verdictLine = "Issue #$IssueNumber : éligible au dispatch (prise en charge par le worker)"
    }

    return [pscustomobject]@{
        DispatchedToOther = $dispatchedToOther
        DispatchedToMe    = $dispatchedToMe
        Eligible          = $eligible
        Notes             = $notes
        VerdictLine       = $verdictLine
    }
}
