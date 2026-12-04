$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$cpu = Get-CimInstance Win32_Processor | Select-Object Name,NumberOfCores,NumberOfLogicalProcessors
$gpu = Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion
$ram = (Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory
$disk = Get-PSDrive -Name (Get-Item $root).PSDrive.Name
$python = & py -3.11 --version 2>&1
if ($LASTEXITCODE -ne 0) { throw 'Python 3.11 is required' }
[ordered]@{ python="$python"; cpu=@($cpu); gpu=@($gpu); ramGiB=[math]::Round($ram/1GB,2); freeDiskGiB=[math]::Round($disk.Free/1GB,2); nvidiaSmiAvailable=[bool](Get-Command nvidia-smi -ErrorAction SilentlyContinue) } | ConvertTo-Json -Depth 4
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
  & nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv
}
