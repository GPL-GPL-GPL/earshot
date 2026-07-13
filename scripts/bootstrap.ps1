#requires -Version 5.1
<#
  Earshot v2 bootstrap: probe -> winget install -> re-probe.

  Extends the salvaged `Need` helper (earshot-refactor-fleet-4/Install-Earshot.ps1)
  from "probe -> open download page -> exit" to unattended winget installs.

  Handles:
    - MSVC Build Tools (VCTools workload, via vswhere probe)   [winget]
    - rustup (+ `rustup default stable-msvc` after install)    [winget]
    - uv                                                       [winget]
    - Node.js LTS                                              [probe only - warns]
  Then dependency sync:
    - `uv sync`     (repo root pyproject.toml, engine\ fallback; SKIP if neither)
    - `npm install` (repo root package.json,   shell\  fallback; SKIP if neither)

  Idempotent: with everything installed it prints all-green and exits fast.
  Ends with a Norton/AV exclusion advisory (printed text only - changes nothing).

  Usage:
    .\scripts\bootstrap.ps1              # probe, install what is missing, sync deps
    .\scripts\bootstrap.ps1 -CheckOnly   # probe + report only; no installs, no syncs

  PowerShell 5.1-safe: no &&, no ternary, ASCII only.
#>

[CmdletBinding()]
param(
    [switch]$CheckOnly
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot

$script:Failures = @()
$script:Warnings = @()

function Update-SessionPath {
    # Fresh installs write PATH to the registry; this session will not see them
    # without a refresh. Also make sure ~\.cargo\bin is reachable.
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = $machine + ';' + $user
    $cargoBin = Join-Path $env:USERPROFILE '.cargo\bin'
    if ((Test-Path $cargoBin) -and ($env:Path -notlike ('*' + $cargoBin + '*'))) {
        $env:Path = $env:Path + ';' + $cargoBin
    }
}

function Invoke-Winget {
    param([Parameter(Mandatory = $true)][string[]]$WingetArgs)
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) {
        throw 'winget is not available on this machine (install "App Installer" from the Microsoft Store).'
    }
    & winget @WingetArgs
    if ($LASTEXITCODE -ne 0) {
        throw ('winget exited with code {0}' -f $LASTEXITCODE)
    }
}

function Need {
    # Probe; if missing and an installer scriptblock was given, install and re-probe.
    param(
        [Parameter(Mandatory = $true)][string]$Label,
        [Parameter(Mandatory = $true)][scriptblock]$Probe,
        [scriptblock]$Install,
        [string]$Hint,
        [switch]$WarnOnly
    )
    Write-Host ('  {0,-20}' -f $Label) -NoNewline
    $ok = $false
    try { $ok = [bool](& $Probe) } catch { $ok = $false }
    if ($ok) {
        Write-Host '[ OK ]' -ForegroundColor Green
        return
    }
    if ($WarnOnly -or $CheckOnly -or ($null -eq $Install)) {
        if ($WarnOnly) {
            Write-Host '[WARN] missing' -ForegroundColor Yellow
            $script:Warnings += $Label
        } else {
            Write-Host '[MISS]' -ForegroundColor Red
            $script:Failures += $Label
        }
        if ($Hint) { Write-Host ('      {0}' -f $Hint) -ForegroundColor Yellow }
        if ($CheckOnly -and -not $WarnOnly) {
            Write-Host '      (re-run without -CheckOnly to install via winget)' -ForegroundColor Yellow
        }
        return
    }
    Write-Host '[....] missing -> installing via winget' -ForegroundColor Yellow
    if ($Hint) { Write-Host ('      {0}' -f $Hint) -ForegroundColor Yellow }
    try {
        & $Install
    } catch {
        Write-Host ('      install error: {0}' -f $_.Exception.Message) -ForegroundColor Red
    }
    Update-SessionPath
    $ok = $false
    try { $ok = [bool](& $Probe) } catch { $ok = $false }
    Write-Host ('  {0,-20}' -f $Label) -NoNewline
    if ($ok) {
        Write-Host '[ OK ] (installed)' -ForegroundColor Green
    } else {
        Write-Host '[FAIL] still missing after install attempt' -ForegroundColor Red
        $script:Failures += $Label
    }
}

Write-Host ''
Write-Host 'Earshot v2 bootstrap (probe -> winget install -> re-probe)' -ForegroundColor Cyan
Write-Host ('  repo: {0}' -f $RepoRoot)
Update-SessionPath

# ---------------------------------------------------------------- toolchain --
Write-Host ''
Write-Host 'Toolchain' -ForegroundColor Cyan

Need 'MSVC Build Tools' {
    if (Get-Command link.exe -ErrorAction SilentlyContinue) { return $true }
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    if (Test-Path $vswhere) {
        $p = & $vswhere -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath -latest
        if ($p) { return $true }
    }
    return $false
} {
    Write-Host '      (VC workload download is several GB - this can take 10-30 min)' -ForegroundColor Yellow
    Invoke-Winget @(
        'install', '--id', 'Microsoft.VisualStudio.2022.BuildTools', '-e',
        '--accept-package-agreements', '--accept-source-agreements',
        '--override', '--quiet --wait --norestart --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended'
    )
} 'C++ build tools (VCTools workload) - required to link the Tauri shell.'

Need 'rustup' {
    if (Get-Command rustup -ErrorAction SilentlyContinue) { return $true }
    return (Test-Path (Join-Path $env:USERPROFILE '.cargo\bin\rustup.exe'))
} {
    Invoke-Winget @(
        'install', '--id', 'Rustlang.Rustup', '-e', '--silent',
        '--accept-package-agreements', '--accept-source-agreements'
    )
    Update-SessionPath
    $rustup = $null
    $cmd = Get-Command rustup -ErrorAction SilentlyContinue
    if ($cmd) {
        $rustup = $cmd.Source
    } else {
        $candidate = Join-Path $env:USERPROFILE '.cargo\bin\rustup.exe'
        if (Test-Path $candidate) { $rustup = $candidate }
    }
    if ($rustup) {
        Write-Host '      setting default toolchain: stable-msvc' -ForegroundColor Yellow
        & $rustup default stable-msvc
        if ($LASTEXITCODE -ne 0) { throw 'rustup default stable-msvc failed' }
    }
} 'Rust toolchain manager (stable-msvc).'

Need 'uv' {
    return [bool](Get-Command uv -ErrorAction SilentlyContinue)
} {
    Invoke-Winget @(
        'install', '--id', 'astral-sh.uv', '-e', '--silent',
        '--accept-package-agreements', '--accept-source-agreements'
    )
} 'Python project/venv manager.'

# Node: probe only. Do not force-install - a working Node already exists on the
# dev machine and a surprise side-by-side install breaks npm shims.
Need 'Node.js LTS' {
    return ((Get-Command node -ErrorAction SilentlyContinue) -and (Get-Command npm -ErrorAction SilentlyContinue))
} -WarnOnly -Hint 'Not auto-installed. Get Node LTS yourself: winget install OpenJS.NodeJS.LTS'

# ------------------------------------------------------------- dependencies --
Write-Host ''
Write-Host 'Dependencies' -ForegroundColor Cyan

# uv sync: repo root is the designed home for the uv project; fall back to
# engine\ mid-build (W0 components land in parallel).
$uvDir = $null
if (Test-Path (Join-Path $RepoRoot 'pyproject.toml')) {
    $uvDir = $RepoRoot
} elseif (Test-Path (Join-Path $RepoRoot 'engine\pyproject.toml')) {
    $uvDir = Join-Path $RepoRoot 'engine'
}
Write-Host '  uv sync             ' -NoNewline
if ($CheckOnly) {
    Write-Host '[SKIP] -CheckOnly' -ForegroundColor Yellow
} elseif ($null -eq $uvDir) {
    Write-Host '[SKIP] no pyproject.toml yet (engine not built)' -ForegroundColor Yellow
} elseif (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host '[FAIL] uv not on PATH' -ForegroundColor Red
    $script:Failures += 'uv sync'
} else {
    Write-Host ('running in {0}' -f $uvDir) -ForegroundColor Yellow
    Push-Location $uvDir
    try {
        & uv sync
        $code = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    Write-Host '  uv sync             ' -NoNewline
    if ($code -eq 0) {
        Write-Host '[ OK ]' -ForegroundColor Green
    } else {
        Write-Host ('[FAIL] exit {0}' -f $code) -ForegroundColor Red
        $script:Failures += 'uv sync'
    }
}

# npm install: same story - root package.json preferred, shell\ fallback.
$npmDir = $null
if (Test-Path (Join-Path $RepoRoot 'package.json')) {
    $npmDir = $RepoRoot
} elseif (Test-Path (Join-Path $RepoRoot 'shell\package.json')) {
    $npmDir = Join-Path $RepoRoot 'shell'
}
Write-Host '  npm install         ' -NoNewline
if ($CheckOnly) {
    Write-Host '[SKIP] -CheckOnly' -ForegroundColor Yellow
} elseif ($null -eq $npmDir) {
    Write-Host '[SKIP] no package.json yet (shell not built)' -ForegroundColor Yellow
} elseif (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    Write-Host '[FAIL] npm not on PATH (see Node.js LTS warning above)' -ForegroundColor Red
    $script:Failures += 'npm install'
} else {
    Write-Host ('running in {0}' -f $npmDir) -ForegroundColor Yellow
    Push-Location $npmDir
    try {
        & npm install
        $code = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    Write-Host '  npm install         ' -NoNewline
    if ($code -eq 0) {
        Write-Host '[ OK ]' -ForegroundColor Green
    } else {
        Write-Host ('[FAIL] exit {0}' -f $code) -ForegroundColor Red
        $script:Failures += 'npm install'
    }
}

# -------------------------------------------------------------- AV advisory --
Write-Host ''
Write-Host 'Norton / antivirus advisory (manual step - this script changes nothing)' -ForegroundColor Cyan
Write-Host '  Real-time scanning slows Rust/CUDA builds badly and can quarantine'
Write-Host '  freshly-linked dev binaries. Consider adding scan EXCLUSIONS for:'
Write-Host ('    {0}' -f (Join-Path $env:USERPROFILE '.cargo'))
Write-Host ('    {0}' -f (Join-Path $env:USERPROFILE '.rustup'))
Write-Host ('    {0}' -f (Join-Path $RepoRoot 'shell\src-tauri\target'))
Write-Host '  Norton 360: Settings > Antivirus > Scans and Risks >'
Write-Host '  Items to Exclude from Auto-Protect / from Scans.'

# ------------------------------------------------------------------ summary --
Write-Host ''
if ($script:Failures.Count -gt 0) {
    Write-Host ('Bootstrap INCOMPLETE - failed: {0}' -f ($script:Failures -join ', ')) -ForegroundColor Red
    exit 1
}
if ($script:Warnings.Count -gt 0) {
    Write-Host ('Bootstrap OK with warnings: {0}' -f ($script:Warnings -join ', ')) -ForegroundColor Yellow
    exit 0
}
Write-Host 'Bootstrap complete - all green.' -ForegroundColor Green
exit 0
