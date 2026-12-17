# Pocket Idea OS — one-command server start (Windows)
# Usage (normal PowerShell is fine — no admin needed):
#   .\start_server.ps1
# - Adds the NVIDIA cuBLAS/cuDNN DLLs (installed via pip) to PATH so GPU
#   transcription works; if GPU is unavailable the app falls back to CPU.
# - Binds 0.0.0.0:8000 so your laptop AND phone (same Wi-Fi) can reach it.
# - Stop with Ctrl+C.

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

# GPU libraries (nvidia pip wheels) -> PATH for this process only
$sp = Join-Path $PSScriptRoot ".venv\Lib/site-packages/nvidia"
if (Test-Path $sp) {
    $env:PATH = "$sp\cublas\bin;$sp\cudnn\bin;$sp\cuda_nvrtc\bin;$env:PATH"
    Write-Host "[gpu] NVIDIA DLL directories added to PATH"
} else {
    Write-Host "[gpu] nvidia packages not installed -> CPU mode (still works)"
}

# Venv python
$py = Join-Path $PSScriptRoot ".venv/Scripts/python.exe"
if (-not (Test-Path $py)) {
    Write-Host "[error] .venv not found. Run first:"
    Write-Host "        python -m venv .venv"
    Write-Host "        .\.venv\Scripts\Activate.ps1"
    Write-Host "        pip install -r server\requirements.txt"
    Write-Host "        pip install nvidia-cublas-cu12 nvidia-cudnn-cu12==9.*"
    exit 1
}

Write-Host "[net ] Planner: http://<this-PC-ip>:8000/  (find IP with: ipconfig)"
& $py -m uvicorn app:app --host 0.0.0.0 --port 8000 --app-dir server --log-level info
