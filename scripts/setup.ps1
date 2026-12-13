$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)

function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Program failed with exit code $LASTEXITCODE"
    }
}

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw 'Install Python 3.10 or newer and add python.exe to PATH.'
}
if (-not (Get-Command node -ErrorAction SilentlyContinue) -or
    -not (Get-Command npm.cmd -ErrorAction SilentlyContinue)) {
    throw 'Install Node.js 22 or newer with npm.'
}
Invoke-Checked python @('-c', 'import sys; raise SystemExit(sys.version_info < (3, 10))')
$nodeVersion = & node --version
if ($LASTEXITCODE -ne 0 -or $nodeVersion -notmatch '^v(\d+)\.' -or [int]$Matches[1] -lt 22) {
    throw 'Install Node.js 22 or newer with npm.'
}
if (-not (Test-Path -LiteralPath '.venv/Scripts/python.exe')) {
    Invoke-Checked python @('-m', 'venv', '.venv')
}
Invoke-Checked '.venv/Scripts/python.exe' @('-m', 'pip', 'install', '-r', 'requirements.txt')
New-Item -ItemType Directory -Force -Path '.local' | Out-Null
Push-Location -LiteralPath 'extension'
try {
    Invoke-Checked npm.cmd @('ci', '--no-audit', '--no-fund')
    Invoke-Checked npm.cmd @('run', 'compile')
} finally {
    Pop-Location
}
Write-Host 'Setup finished. Open this folder in VS Code and press F5.'
