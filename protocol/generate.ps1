# Regenerates protocol/gen/ (TS + pydantic types) from earshot.protocol.json.
# PowerShell 5.1-safe (no pipeline chain operators, ASCII only).
# Usage: .\protocol\generate.ps1   (extra args are passed to generate.py)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $here 'generate.py'

$uv = Get-Command uv -ErrorAction SilentlyContinue
if ($null -ne $uv) {
    & uv run --no-project python $script @args
    exit $LASTEXITCODE
}

$py = Get-Command python -ErrorAction SilentlyContinue
if ($null -ne $py) {
    & python $script @args
    exit $LASTEXITCODE
}

Write-Error 'Neither uv nor python found on PATH. Install uv (https://astral.sh/uv) or Python 3.12.'
exit 1
