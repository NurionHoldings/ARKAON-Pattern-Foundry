#Requires -Version 5.1
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Output)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$outputPath = [IO.Path]::GetFullPath($Output)
if (Test-Path -LiteralPath $outputPath) { throw 'Output must be a new directory.' }
New-Item -ItemType Directory -Path $outputPath | Out-Null
$dist = Join-Path $outputPath 'dist'
$hostPath = Join-Path $dist 'host'
$previousSeed = $env:PYTHONHASHSEED
try {
    $env:PYTHONHASHSEED = '0'
    Push-Location -LiteralPath $repo
    try {
        python -m PyInstaller --noconfirm --clean --onedir --name arkaon-native-host `
            --paths src --distpath $dist --workpath (Join-Path $outputPath 'work') `
            --specpath $outputPath --noupx scripts/native_windows_host.py
        if ($LASTEXITCODE -ne 0) { throw 'Offline Windows host packaging failed.' }
    } finally { Pop-Location }
} finally { $env:PYTHONHASHSEED = $previousSeed }
Move-Item -LiteralPath (Join-Path $dist 'arkaon-native-host') -Destination $hostPath
$worker = Join-Path $hostPath 'sandbox-worker.exe'
& (Join-Path $PSScriptRoot 'build_native_windows_worker.ps1') -Output $worker
$probe = Join-Path $hostPath 'isolation-probe.exe'
& (Join-Path $PSScriptRoot 'build_native_windows_worker.ps1') -Output $probe -Kind NetworkProbe

$archive = Join-Path $outputPath 'arkaon-native-windows-v1.zip'
Compress-Archive -LiteralPath $hostPath -DestinationPath $archive
Get-FileHash -Algorithm SHA256 -LiteralPath $archive,(Join-Path $hostPath 'arkaon-native-host.exe'),$worker,$probe
