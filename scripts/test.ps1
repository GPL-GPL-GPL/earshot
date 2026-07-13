#requires -Version 5.1
<#
  Earshot v2 test gate. Runs, in order:

    engine pytest      uv run pytest engine/tests -q   (repo-root uv project;
                                                        falls back to engine\)
    protocol regen     uv run pytest protocol -q       (regen-diff drift guard)
    shell typecheck    npm run typecheck               (in shell\)
    shell build        npm run build                   (in shell\)
    cargo check        cargo check                     (in shell\src-tauri\)

  Prints a pass/fail summary table; exits nonzero if anything FAILed.
  Components that do not exist yet get a SKIP row, not a crash - W0 parts
  land in parallel. PowerShell 5.1-safe.
#>

[CmdletBinding()]
param()

$ErrorActionPreference = 'Continue'
$RepoRoot = Split-Path -Parent $PSScriptRoot

# Fresh shells may not have cargo/uv on PATH yet (installed same day).
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
$cargoBin = Join-Path $env:USERPROFILE '.cargo\bin'
if ((Test-Path $cargoBin) -and ($env:Path -notlike ('*' + $cargoBin + '*'))) {
    $env:Path = $env:Path + ';' + $cargoBin
}

$script:Results = @()

function Add-Result {
    param([string]$Name, [string]$Status, [string]$Time, [string]$Note)
    $script:Results += New-Object PSObject -Property @{
        Name   = $Name
        Status = $Status
        Time   = $Time
        Note   = $Note
    }
}

function Invoke-Step {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$WorkDir,
        [Parameter(Mandatory = $true)][string]$Exe,
        [Parameter(Mandatory = $true)][string[]]$StepArgs
    )
    Write-Host ''
    Write-Host ('=== {0}: {1} {2}  (in {3}) ===' -f $Name, $Exe, ($StepArgs -join ' '), $WorkDir) -ForegroundColor Cyan
    if (-not (Get-Command $Exe -ErrorAction SilentlyContinue)) {
        Write-Host ('  {0} not on PATH - run scripts\bootstrap.ps1' -f $Exe) -ForegroundColor Red
        Add-Result $Name 'FAIL' '-' ('{0} not on PATH' -f $Exe)
        return
    }
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $code = 1
    Push-Location $WorkDir
    try {
        & $Exe @StepArgs
        $code = $LASTEXITCODE
    } catch {
        Write-Host $_.Exception.Message -ForegroundColor Red
        $code = 1
    } finally {
        Pop-Location
    }
    $sw.Stop()
    $secs = ('{0:n1}s' -f $sw.Elapsed.TotalSeconds)
    if ($code -eq 0) {
        Add-Result $Name 'PASS' $secs ''
    } else {
        Add-Result $Name 'FAIL' $secs ('exit {0}' -f $code)
    }
}

function Test-NpmScript {
    param([string]$PackageJsonPath, [string]$ScriptName)
    try {
        $pkg = Get-Content -Raw -Path $PackageJsonPath | ConvertFrom-Json
    } catch {
        return $false
    }
    if ($null -eq $pkg) { return $false }
    $scriptsProp = $pkg.PSObject.Properties['scripts']
    if ($null -eq $scriptsProp) { return $false }
    return ($null -ne $scriptsProp.Value.PSObject.Properties[$ScriptName])
}

Write-Host ''
Write-Host 'Earshot v2 test gate' -ForegroundColor Cyan
Write-Host ('  repo: {0}' -f $RepoRoot)

# --------------------------------------------------------------- engine ------
$engineTests = Join-Path $RepoRoot 'engine\tests'
if (Test-Path (Join-Path $RepoRoot 'pyproject.toml')) {
    if (Test-Path $engineTests) {
        Invoke-Step 'engine pytest' $RepoRoot 'uv' @('run', 'pytest', 'engine/tests', '-q')
    } else {
        Add-Result 'engine pytest' 'SKIP' '-' 'engine/tests not built yet'
    }
} elseif (Test-Path (Join-Path $RepoRoot 'engine\pyproject.toml')) {
    if (Test-Path $engineTests) {
        Invoke-Step 'engine pytest' (Join-Path $RepoRoot 'engine') 'uv' @('run', 'pytest', 'tests', '-q')
    } else {
        Add-Result 'engine pytest' 'SKIP' '-' 'engine/tests not built yet'
    }
} else {
    Add-Result 'engine pytest' 'SKIP' '-' 'engine not built yet'
}

# ------------------------------------------------------------- protocol ------
$protocolTest = Join-Path $RepoRoot 'protocol\test_regen.py'
if (Test-Path $protocolTest) {
    Invoke-Step 'protocol regen' $RepoRoot 'uv' @('run', 'pytest', 'protocol', '-q')
} else {
    Add-Result 'protocol regen' 'SKIP' '-' 'protocol tests not built yet'
}

# ---------------------------------------------------------------- shell ------
$shellDir = Join-Path $RepoRoot 'shell'
$pkgJson = Join-Path $shellDir 'package.json'
if (-not (Test-Path $pkgJson)) {
    Add-Result 'shell typecheck' 'SKIP' '-' 'shell not built yet'
    Add-Result 'shell build' 'SKIP' '-' 'shell not built yet'
} elseif (-not (Test-Path (Join-Path $shellDir 'node_modules'))) {
    Add-Result 'shell typecheck' 'FAIL' '-' 'node_modules missing - run scripts\bootstrap.ps1'
    Add-Result 'shell build' 'FAIL' '-' 'node_modules missing - run scripts\bootstrap.ps1'
} else {
    if (Test-NpmScript $pkgJson 'typecheck') {
        Invoke-Step 'shell typecheck' $shellDir 'npm' @('run', 'typecheck')
    } else {
        Add-Result 'shell typecheck' 'SKIP' '-' 'no "typecheck" script in package.json yet'
    }
    if (Test-NpmScript $pkgJson 'build') {
        Invoke-Step 'shell build' $shellDir 'npm' @('run', 'build')
    } else {
        Add-Result 'shell build' 'SKIP' '-' 'no "build" script in package.json yet'
    }
}

# ---------------------------------------------------------------- rust -------
$tauriDir = Join-Path $RepoRoot 'shell\src-tauri'
if (Test-Path (Join-Path $tauriDir 'Cargo.toml')) {
    Invoke-Step 'cargo check' $tauriDir 'cargo' @('check')
} else {
    Add-Result 'cargo check' 'SKIP' '-' 'shell/src-tauri not built yet'
}

# -------------------------------------------------------------- summary ------
Write-Host ''
Write-Host 'Summary' -ForegroundColor Cyan
Write-Host ('  {0,-18} {1,-6} {2,8}  {3}' -f 'Step', 'Status', 'Time', 'Note')
Write-Host ('  {0,-18} {1,-6} {2,8}  {3}' -f '----', '------', '----', '----')
foreach ($r in $script:Results) {
    $color = 'Green'
    if ($r.Status -eq 'FAIL') { $color = 'Red' }
    if ($r.Status -eq 'SKIP') { $color = 'Yellow' }
    Write-Host ('  {0,-18} {1,-6} {2,8}  {3}' -f $r.Name, $r.Status, $r.Time, $r.Note) -ForegroundColor $color
}

$failed = @($script:Results | Where-Object { $_.Status -eq 'FAIL' })
Write-Host ''
if ($failed.Count -gt 0) {
    Write-Host ('FAILED: {0} step(s)' -f $failed.Count) -ForegroundColor Red
    exit 1
}
Write-Host 'All executed steps passed.' -ForegroundColor Green
exit 0
