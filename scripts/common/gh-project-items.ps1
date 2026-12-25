# ============================================================================
# gh-project-items.ps1 -- the issues held by a GitHub Project, for 1 point a page
# ============================================================================
# `gh project item-list` reads every field value of every item. On Project #67
# (3 955 items on 2026-12-25) two such reads in a row are refused by GitHub with
# "API rate limit already exceeded", while `gh api rate_limit` still announces
# more than 3 000 points left. The daily reconcile reads the project once per
# repository, so its second repository was never reconciled.
#
# A reconcile needs two things per item: its id and the URL of its issue. Asked
# for those only, a page of 100 items costs 1 point (measured, `rateLimit.cost`).
#
# Same contract as gh-issues.ps1: @{ Ok; Items; Total; Error }. A failure is never
# an empty list, and an incomplete read is a failure: the caller adds what it does
# not find, then resets the Status of what it added.
# ============================================================================

$script:ProjectIssueItemQuery = (
    'query($owner: String!, $number: Int!, $endCursor: String) { user(login: $owner) { ' +
    'projectV2(number: $number) { items(first: 100, after: $endCursor) { ' +
    'totalCount pageInfo { hasNextPage endCursor } ' +
    'nodes { id content { ... on Issue { url } } } } } } }'
)
# One compact JSON line per page.
$script:ProjectIssueItemJq = (
    '.data.user.projectV2.items | {total: .totalCount, last: (.pageInfo.hasNextPage | not), ' +
    'items: [.nodes[] | {id: .id, url: .content.url}]}'
)

function Get-ProjectIssueItem {
    <#
    .SYNOPSIS
        Every item of a user-owned GitHub Project, reduced to its id and issue URL.
    .OUTPUTS
        @{ Ok = bool; Items = {id, url}[]; Total = int; Error = string }
        `url` is empty for a pull request, a draft or a hidden item.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Owner,
        [Parameter(Mandatory)][int]$ProjectNumber
    )

    function New-Failure([string]$Message) {
        [pscustomobject]@{ Ok = $false; Items = @(); Total = 0; Error = $Message }
    }

    # Under PowerShell 5.1 with ErrorActionPreference=Stop, a redirected native stderr
    # is a terminating error (#3731): the exit code decides here, not the stream.
    $ErrorActionPreference = 'Continue'
    $errFile = [System.IO.Path]::GetTempFileName()
    try {
        # --paginate only feeds a variable named exactly `endCursor`.
        $out = & gh api graphql --paginate -f "owner=$Owner" -F "number=$ProjectNumber" `
            -f "query=$script:ProjectIssueItemQuery" --jq $script:ProjectIssueItemJq 2>$errFile
        $exitCode = $LASTEXITCODE
        $stderr = "$(Get-Content -LiteralPath $errFile -Raw -ErrorAction SilentlyContinue)".Trim()
    }
    catch {
        return New-Failure "gh api graphql threw: $($_.Exception.Message)"
    }
    finally {
        Remove-Item -LiteralPath $errFile -Force -ErrorAction SilentlyContinue
    }

    if ($exitCode -ne 0) {
        $why = if ($stderr) { $stderr } else { "$($out | Select-Object -Last 1)" }
        return New-Failure "gh api graphql exited ${exitCode}: $why"
    }

    # Ordinal: node ids differ by case alone, and `@{}` ignores case (2 of 3 955 were lost).
    $byId = New-Object System.Collections.Hashtable ([System.StringComparer]::Ordinal)
    $total = 0
    $sawLastPage = $false
    foreach ($line in @($out)) {
        if (-not "$line".Trim()) { continue }
        try { $page = $line | ConvertFrom-Json }
        catch { return New-Failure "unreadable page: $($_.Exception.Message)" }
        $total = [int]$page.total
        $sawLastPage = [bool]$page.last
        foreach ($item in @($page.items)) {
            if ($item.id) { $byId[$item.id] = [pscustomobject]@{ id = $item.id; url = "$($item.url)" } }
        }
    }

    if (-not $sawLastPage) { return New-Failure 'the last page was never served' }
    if ($byId.Count -lt $total) {
        return New-Failure "incomplete read: $($byId.Count) distinct items for a total of $total"
    }

    [pscustomobject]@{ Ok = $true; Items = @($byId.Values); Total = $total; Error = '' }
}
