#requires -Version 5.1
<#
  Earshot v2 doctor: thin wrapper around the engine's self-diagnosis.

    uv run earshot-engine doctor

  Runs from the repo-root uv project if pyproject.toml exists there, else from
  engine\. Extra arguments are passed through to the doctor command.
  Exits with the doctor's exit code. PowerShell 5.1-safe.
#>

[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot

# Fresh shells may not have uv on PATH yet (installed same day).
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')

$workDir = $null
if (Test-Path (Join-Path $RepoRoot 'pyproject.toml')) {
    $workDir = $RepoRoot
} elseif (Test-Path (Join-Path $RepoRoot 'engine\pyproject.toml')) {
    $workDir = Join-Path $RepoRoot 'engine'
}
if ($null -eq $workDir) {
    Write-Host 'doctor: engine not built yet (no pyproject.toml at repo root or in engine\).' -ForegroundColor Yellow
    exit 2
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host 'doctor: uv not on PATH - run scripts\bootstrap.ps1 first.' -ForegroundColor Red
    exit 2
}

if ($null -eq $Rest) { $Rest = @() }
Push-Location $workDir
try {
    & uv run earshot-engine doctor @Rest
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $code
