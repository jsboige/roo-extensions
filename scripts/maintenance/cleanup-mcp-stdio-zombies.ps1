#!/usr/bin/env pwsh
# Thin wrapper — delegates to scripts/mcp/cleanup-mcp-zombies.ps1 -Mode Stdio
#
# CONSOLIDATION (#3323, 2026-08-31):
# - This script previously implemented stdio npx wrapper cleanup (#2675).
# - Logic absorbed into scripts/mcp/cleanup-mcp-zombies.ps1 as `-Mode Stdio`.
# - This file is preserved as a thin wrapper for backwards compatibility
#   (Issue #2675 + install-mcp-zombie-cleanup-schtask.ps1 reference this filename).
# - Original archived to scripts/_archive/cleanup-3323-2026-08-31/cleanup-mcp-stdio-zombies.ps1.
#
# #5153: the old forwarder built `@('-Mode','Stdio') + $args` and SPLATTED the array, which
# binds positionally — `-Mode` landed in -OlderThanHours ([int]) and every call died on
# "Impossible de convertir la valeur «-Mode» en type System.Int32". Scheduled tasks installed
# before the fix still point at this wrapper with `-Execute -MinAgeHours 18`, so the arguments
# are now declared and forwarded BY NAME, and only when the caller actually supplied them.

[CmdletBinding()]
param(
    [switch]$Execute,
    [switch]$IncludeAllMcp,
    [string]$McpRoot,
    [string]$CodeProcessName,
    [int]$MinAgeHours,
    [int]$OlderThanHours
)

$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = (Get-Item "$scriptDir\..\..").FullName
$target = Join-Path $repoRoot "scripts\mcp\cleanup-mcp-zombies.ps1"

if (-not (Test-Path $target)) {
    Write-Host "[ERROR] cleanup-mcp-zombies.ps1 not found at: $target" -ForegroundColor Red
    exit 1
}

$forward = @{}
foreach ($name in 'Execute', 'IncludeAllMcp', 'McpRoot', 'CodeProcessName', 'MinAgeHours', 'OlderThanHours') {
    if ($PSBoundParameters.ContainsKey($name)) { $forward[$name] = $PSBoundParameters[$name] }
}

& $target -Mode Stdio @forward
exit $LASTEXITCODE
