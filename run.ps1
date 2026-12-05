# Set up (first run) and start FacadeIQ on http://127.0.0.1:8000
# Set $env:SKIP_AI = "1" before the first run to skip the AI model (~1 GB with PyTorch).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path ".venv")) {
    python -m venv .venv
    .\.venv\Scripts\python -m pip install --upgrade pip
    .\.venv\Scripts\pip install -r requirements.txt
    if ($env:SKIP_AI -ne "1") {
        Write-Host "Installing AI detection (PyTorch CPU + transformers)..."
        $ErrorActionPreference = "Continue"
        .\.venv\Scripts\pip install -r requirements-ai.txt
        if ($LASTEXITCODE -ne 0) { Write-Warning "AI install failed - continuing with the classical detector." }
        $ErrorActionPreference = "Stop"
    }
}
Write-Host "Open http://127.0.0.1:8000 in your browser (Ctrl+C to stop)"
.\.venv\Scripts\python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
