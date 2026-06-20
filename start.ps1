Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$venv = Join-Path $root ".venv"
$pythonExe = Join-Path $venv "Scripts\\python.exe"

if (-not (Test-Path $venv)) {
    python -m venv $venv
}

& $pythonExe -m pip install --upgrade pip
& $pythonExe -m pip install -r (Join-Path $root "requirements.txt")
& $pythonExe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
