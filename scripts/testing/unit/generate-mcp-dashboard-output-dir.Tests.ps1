<#
.SYNOPSIS
    #5257 witness: without -OutputDir, generate-mcp-dashboard.ps1 writes into
    <repo>/outputs, never into $env:ROOSYNC_SHARED_PATH/dashboards.

.DESCRIPTION
    The MCP report is a DERIVED, local artifact. Its default used to be
    `$env:ROOSYNC_SHARED_PATH/dashboards` — the last writer of the GDrive
    `dashboards` family outside PG and outside the timestamped export mirror,
    which kept the freeze criterion of #4131 from holding (#5257 constat,
    measure of 09/12 08:27Z on myia-ai-01).

    Witness contract: same temp shared path, no -OutputDir →
      * nothing is written under `<temp>/dashboards`;
      * one file appears at `<repo>/outputs/mcp-dashboard.md`.
    ROOSYNC_SHARED_PATH stays REQUIRED (input only: the compared inventories),
    so the temp path is populated-empty rather than unset — the guard itself is
    covered by the existing Bug #368 behaviour, not by this witness.

    The script runs in a child powershell.exe: its main body is straight-line
    code with an `exit 1` guard, so it cannot be dot-sourced in-process.
    Side effects are undone in AfterAll (the repo file did not exist before).
#>

Describe 'generate-mcp-dashboard default output dir (#5257)' {
    BeforeAll {
        $repoRoot = (Resolve-Path "$PSScriptRoot\..\..\..").Path
        $script:ScriptPath = Join-Path $repoRoot 'scripts\roosync\generate-mcp-dashboard.ps1'
        $script:RepoOut = Join-Path $repoRoot 'outputs\mcp-dashboard.md'
        $script:RepoOutExisted = Test-Path -LiteralPath $script:RepoOut

        $script:Shared = Join-Path ([IO.Path]::GetTempPath()) ("g5257-" + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $script:Shared -Force | Out-Null

        $previousShared = $env:ROOSYNC_SHARED_PATH
        try {
            $env:ROOSYNC_SHARED_PATH = $script:Shared
            $script:Output = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script:ScriptPath 2>&1
            $script:ExitCode = $LASTEXITCODE
        }
        finally {
            $env:ROOSYNC_SHARED_PATH = $previousShared
        }

        $script:SharedOut = Join-Path $script:Shared 'dashboards\mcp-dashboard.md'
    }

    AfterAll {
        Remove-Item -LiteralPath $script:Shared -Recurse -Force -ErrorAction SilentlyContinue
        if (-not $script:RepoOutExisted) {
            Remove-Item -LiteralPath $script:RepoOut -Force -ErrorAction SilentlyContinue
        }
    }

    It 'succeeded with an empty shared path (inputs absent is not an error)' {
        $script:ExitCode | Should -Be 0 -Because ("output: " + ($script:Output -join ' | '))
    }

    It 'wrote nothing into $ROOSYNC_SHARED_PATH/dashboards' {
        Test-Path -LiteralPath $script:SharedOut | Should -BeFalse
    }

    It 'wrote outputs/mcp-dashboard.md into the repository root' {
        Test-Path -LiteralPath $script:RepoOut | Should -BeTrue
    }

    It 'announced the repository-local path, not the shared one' {
        # The Output: line is the script's own witness of where it writes.
        $line = $script:Output | Where-Object { $_ -match '^Output:\s*(.+)$' } | Select-Object -First 1
        $line | Should -Not -BeNullOrEmpty
        $line | Should -Not -Match [regex]::Escape($script:Shared)
        $line | Should -Match 'outputs'
    }
}
