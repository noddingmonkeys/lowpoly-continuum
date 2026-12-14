# LowPoly Continuum — Windows launcher
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating local Python environment..."
    python -m venv .venv
}

$py = ".venv\Scripts\python.exe"
& $py -m pip install --disable-pip-version-check -q -r requirements.txt
Write-Host "Starting LowPoly Continuum at http://127.0.0.1:8765"
& $py -m app.server
