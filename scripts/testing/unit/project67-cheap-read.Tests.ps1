<#
.SYNOPSIS
    Guard: the Project #67 reconcile reads the project for 1 GraphQL point a page, and an
    incomplete read is a failure.

.DESCRIPTION
    From 2026-12-09 to 2026-12-25 every daily reconcile died on its second repository:
    `gh project item-list` reads every field value of 3 955 items, and the second read in a
    row was refused ("API rate limit already exceeded"). 23 of the 31 open issues of
    jsboige-mcp-servers were missing from the board.

    `gh` is replaced by a function, so nothing here reaches the network.
#>

Describe 'Get-ProjectIssueItem' {
    BeforeAll {
        $script:root = Join-Path $PSScriptRoot '../../..'
        . (Join-Path $root 'scripts/common/gh-project-items.ps1')

        function New-Page([int]$Total, [bool]$Last, [object[]]$Items) {
            [pscustomobject]@{ total = $Total; last = $Last; items = $Items } | ConvertTo-Json -Depth 5 -Compress
        }
        function New-BoardItem([string]$Id, $Url) { [pscustomobject]@{ id = $Id; url = $Url } }

        function gh {
            $script:ghCalls += , @($args)
            if ($script:ghStderr) { Write-Error $script:ghStderr }
            $script:ghPages
            $global:LASTEXITCODE = $script:ghExit
        }
    }

    BeforeEach {
        $script:ghCalls = @(); $script:ghPages = @(); $script:ghExit = 0; $script:ghStderr = ''
    }

    It 'joins the pages and asks for ids and issue URLs only' {
        $script:ghPages = @(
            (New-Page 3 $false @((New-BoardItem 'A1' 'https://github.com/o/r/issues/1'), (New-BoardItem 'A2' $null))),
            (New-Page 3 $true @((New-BoardItem 'A3' 'https://github.com/o/r/issues/3')))
        )
        $r = Get-ProjectIssueItem -Owner o -ProjectNumber 67
        $r.Ok | Should -BeTrue
        $r.Total | Should -Be 3
        @($r.Items | Where-Object { $_.url }).Count | Should -Be 2
        ($r.Items | Where-Object { $_.id -ceq 'A2' }).url | Should -BeNullOrEmpty

        $call = $script:ghCalls[0] -join ' '
        $call | Should -Match '^api graphql --paginate '
        $call | Should -Match 'after: \$endCursor' -Because '--paginate feeds no other variable name'
        $call | Should -Not -Match 'fieldValues' -Because 'the field values are what made the read expensive'
    }

    It 'keeps two node ids that differ by case alone' {
        # Measured on the real board: 3 955 ids, 3 953 once the case is ignored.
        $script:ghPages = @(New-Page 2 $true @(
                (New-BoardItem 'PVTI_xhVa' 'https://github.com/o/r/issues/1'),
                (New-BoardItem 'PVTI_xhVA' 'https://github.com/o/r/issues/2')))
        $r = Get-ProjectIssueItem -Owner o -ProjectNumber 67
        $r.Ok | Should -BeTrue
        $r.Items.Count | Should -Be 2
    }

    It 'reports a refused call with the message of gh' {
        $script:ghExit = 1
        $script:ghStderr = 'API rate limit already exceeded'
        $r = Get-ProjectIssueItem -Owner o -ProjectNumber 67
        $r.Ok | Should -BeFalse
        $r.Items.Count | Should -Be 0
        $r.Error | Should -Match 'exited 1'
        $r.Error | Should -Match 'already exceeded'
    }

    It 'refuses a read that <why>' -ForEach @(
        @{ why = 'misses items'; last = $true; total = 5; expected = 'incomplete read: 1 .* 5' }
        @{ why = 'stops before the last page'; last = $false; total = 1; expected = 'last page' }
    ) {
        $script:ghPages = @(New-Page $total $last @((New-BoardItem 'A1' 'https://github.com/o/r/issues/1')))
        $r = Get-ProjectIssueItem -Owner o -ProjectNumber 67
        $r.Ok | Should -BeFalse
        $r.Error | Should -Match $expected
    }

    It 'refuses the same page served twice' {
        $page = @((New-BoardItem 'A1' 'https://github.com/o/r/issues/1'))
        $script:ghPages = @((New-Page 2 $false $page), (New-Page 2 $true $page))
        (Get-ProjectIssueItem -Owner o -ProjectNumber 67).Ok | Should -BeFalse
    }
}

Describe 'sync-issues-to-project.ps1 on the cheap read' {
    BeforeAll {
        $script:syncScript = Join-Path $PSScriptRoot '../../../scripts/github/sync-issues-to-project.ps1'

        # The board holds roo-extensions#7; both repositories have an open issue 7.
        # State goes through one object: called from the script under test, `$script:` would
        # name THAT script's scope.
        function gh {
            $call = $args -join ' '
            $board.calls += $call
            $global:LASTEXITCODE = 0
            if ($call -like 'api graphql*') {
                $board.page
                $global:LASTEXITCODE = $board.exit
            }
            elseif ($call -like 'api *repos/jsboige/*/issues?*') {
                '{"number":7,"title":"seven","body":"","state":"open","url":"https://github.com/jsboige/x/issues/7","updatedAt":"2026-12-25T00:00:00Z","labels":[],"assignees":[],"is_pr":false}'
            }
            else { $global:LASTEXITCODE = 1 }
        }
    }

    BeforeEach {
        $script:board = @{
            calls = @()
            exit  = 0
            page  = '{"total":1,"last":true,"items":[{"id":"A","url":"https://github.com/jsboige/roo-extensions/issues/7"}]}'
        }
    }

    It 'finds <missing> missing issue(s) for <repo>' -ForEach @(
        @{ repo = 'roo-extensions'; missing = 0 }
        @{ repo = 'jsboige-mcp-servers'; missing = 1 }
    ) {
        $out = & $syncScript -Repo $repo -DryRun 6>&1 | Out-String
        $LASTEXITCODE | Should -Be 0
        $out | Should -Match "Missing from project: $missing issues"
        ($board.calls -join "`n") | Should -Not -Match 'project item-list'
    }

    It 'stops before the issues when the board could not be read' {
        $board.page = @()
        $board.exit = 1
        $out = & $syncScript -Repo jsboige-mcp-servers -DryRun 6>&1 | Out-String
        $LASTEXITCODE | Should -Be 1
        $out | Should -Match 'Failed to fetch project items: gh api graphql exited 1'
        $out | Should -Not -Match 'Would add'
    }
}
