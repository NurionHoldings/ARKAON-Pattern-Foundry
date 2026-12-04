param([switch]$Install)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
if (-not $Install) { Write-Host 'Dry run: use -Install to create isolated CPU environment and download Python packages. No model downloads.'; exit 0 }
& py -3.11 -m venv .venv-image-ai
if ($LASTEXITCODE -ne 0) { throw 'venv failed' }
$python = Join-Path $PWD '.venv-image-ai/Scripts/python.exe'
& $python -m pip install -r requirements-image-ai.txt
if ($LASTEXITCODE -ne 0) { throw 'dependency installation failed' }
& $python -m pip check
if ($LASTEXITCODE -ne 0) { throw 'dependency check failed' }
& $python -c "import PIL, cv2, onnxruntime, rembg; print(onnxruntime.get_available_providers())"
if ($LASTEXITCODE -ne 0) { throw 'import check failed' }
Write-Host 'Dependency checks passed. Model installation and inference are separate gates.'
