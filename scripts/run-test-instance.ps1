<#
.SYNOPSIS
    Run bql against an isolated, throwaway data directory.

.DESCRIPTION
    Sets BQL_DATA_DIR for this process only, so the test instance and your real one can run
    side by side and neither can see the other's environments, generated documents, or logs.

    What isolation does NOT cover: Google Cloud. If a test environment names a real project
    and you run `apply --no-dry-run`, real datasets are created in that real project. Use
    --offline, or a throwaway project, when you mean to test rather than provision.

.PARAMETER Reset
    Delete the test data directory and exit. Never touches the real one.

.EXAMPLE
    .\scripts\run-test-instance.ps1 list
    .\scripts\run-test-instance.ps1 plan acme --offline
    .\scripts\run-test-instance.ps1 -Reset
#>
[CmdletBinding()]
param(
    [switch]$Reset,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Arguments
)

$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path -Parent $PSScriptRoot
$TestDataDir = Join-Path $RepoRoot '.bql-test'

# Guard: refuse to operate on anything that is not our own dedicated test directory. The
# reset path deletes recursively, and a mistyped override here would delete real state.
$expectedLeaf = '.bql-test'
if ((Split-Path -Leaf $TestDataDir) -ne $expectedLeaf) {
    throw "Refusing to run: the test data directory must be named '$expectedLeaf', got '$TestDataDir'."
}

if ($Reset) {
    if (Test-Path $TestDataDir) {
        Remove-Item -Recurse -Force $TestDataDir
        Write-Host "Removed test data directory: $TestDataDir" -ForegroundColor Yellow
    }
    else {
        Write-Host "Nothing to remove; $TestDataDir does not exist." -ForegroundColor DarkGray
    }
    Write-Host "The test instance is now factory-fresh. Your real data was not touched." -ForegroundColor Green
    return
}

if (-not (Test-Path $TestDataDir)) {
    New-Item -ItemType Directory -Path $TestDataDir | Out-Null
}

# Per-process only. Deliberately not [Environment]::SetEnvironmentVariable with a User or
# Machine scope, which would redirect the real instance too.
$env:BQL_DATA_DIR = $TestDataDir

$python = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { $python = 'python' }

Write-Host "TEST INSTANCE - data directory: $TestDataDir" -ForegroundColor Yellow

if (-not $Arguments -or $Arguments.Count -eq 0) {
    $Arguments = @('--help')
}

& $python -m bqlooker.cli @Arguments
exit $LASTEXITCODE
