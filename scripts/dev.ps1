#requires -Version 5.1
<#
  Earshot v2 dev loop: engine + shell, each in its own PowerShell window.

    engine window:  uv run earshot-engine run --port 8517 --token dev   (in engine\)
    shell window:   npm run tauri dev                                   (in shell\)
                    with EARSHOT_WS=ws://127.0.0.1:8517/?token=dev (attach mode -
                    the shell connects to this engine instead of spawning its own)

  Usage:
    .\scripts\dev.ps1                # engine + shell
    .\scripts\dev.ps1 -EngineOnly    # engine window only
    .\scripts\dev.ps1 -WebOnly       # UI only; prefers `npm run dev:web` (browser
                                     # mode, zero Rust) when the script exists,
                                     # else falls back to `npm run tauri dev`
    .\scripts\dev.ps1 -Mock          # appends --mock to the engine (scripted
                                     # states/RMS - UI dev without the audio stack)
    .\scripts\dev.ps1 -DryRun        # print what would start, start nothing

  Components not built yet are skipped with a note (W0 lands in parallel).
  Stop by closing the spawned windows. PowerShell 5.1-safe.
#>

[CmdletBinding()]
param(
    [switch]$EngineOnly,
    [switch]$WebOnly,
    [switch]$Mock,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot

if ($EngineOnly -and $WebOnly) {
    Write-Host 'Use at most one of -EngineOnly / -WebOnly.' -ForegroundColor Red
    exit 2
}

# Fresh shells may not have cargo/uv on PATH yet (installed same day).
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
$cargoBin = Join-Path $env:USERPROFILE '.cargo\bin'
if ((Test-Path $cargoBin) -and ($env:Path -notlike ('*' + $cargoBin + '*'))) {
    $env:Path = $env:Path + ';' + $cargoBin
}

$WsUrl = 'ws://127.0.0.1:8517/?token=dev'

function Start-DevWindow {
    param(
        [Parameter(Mandatory = $true)][string]$Title,
        [Parameter(Mandatory = $true)][string]$WorkDir,
        [Parameter(Mandatory = $true)][string]$CommandText
    )
    # Single quotes survive the powershell.exe -Command command line; the fixed
    # titles here contain none.
    $inner = "`$Host.UI.RawUI.WindowTitle = '" + $Title + "'; " + $CommandText
    if ($DryRun) {
        Write-Host ('  [dry-run] window "{0}" in {1}' -f $Title, $WorkDir) -ForegroundColor Yellow
        Write-Host ('            {0}' -f $CommandText)
        return
    }
    Start-Process -FilePath 'powershell.exe' -WorkingDirectory $WorkDir `
        -ArgumentList @('-NoExit', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', $inner) | Out-Null
    Write-Host ('  started "{0}": {1}' -f $Title, $CommandText) -ForegroundColor Green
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
Write-Host 'Earshot v2 dev loop' -ForegroundColor Cyan

$startEngine = -not $WebOnly
$startWeb = -not $EngineOnly

if ($startEngine) {
    $engineDir = Join-Path $RepoRoot 'engine'
    if (-not (Test-Path (Join-Path $engineDir 'pyproject.toml'))) {
        Write-Host '  engine: SKIP (engine\pyproject.toml not built yet)' -ForegroundColor Yellow
    } elseif (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        Write-Host '  engine: SKIP (uv not on PATH - run scripts\bootstrap.ps1)' -ForegroundColor Red
    } else {
        $engineCmd = 'uv run earshot-engine run --port 8517 --token dev'
        if ($Mock) { $engineCmd = $engineCmd + ' --mock' }
        Start-DevWindow 'earshot engine' $engineDir $engineCmd
    }
}

if ($startWeb) {
    $shellDir = Join-Path $RepoRoot 'shell'
    $pkgJson = Join-Path $shellDir 'package.json'
    if (-not (Test-Path $pkgJson)) {
        Write-Host '  shell:  SKIP (shell\package.json not built yet)' -ForegroundColor Yellow
    } elseif (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        Write-Host '  shell:  SKIP (npm not on PATH - install Node LTS)' -ForegroundColor Red
    } else {
        $npmCmd = 'npm run tauri dev'
        if ($WebOnly -and (Test-NpmScript $pkgJson 'dev:web')) {
            # browser-mode UI (design shell.md section 5) - no Rust involved
            $npmCmd = 'npm run dev:web'
        }
        $shellCmd = "`$env:EARSHOT_WS = '" + $WsUrl + "'; " + $npmCmd
        Start-DevWindow 'earshot shell' $shellDir $shellCmd
    }
}

Write-Host ''
Write-Host ('  engine WS: {0}' -f $WsUrl)
Write-Host '  stop: close the spawned windows.'
exit 0
