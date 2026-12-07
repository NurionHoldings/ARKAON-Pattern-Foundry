#Requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Output,
    [ValidateSet('Worker', 'NetworkProbe')][string]$Kind = 'Worker'
)

$ErrorActionPreference = 'Stop'
$executable = [IO.Path]::GetFullPath($Output)
if (Test-Path -LiteralPath $executable) { throw 'Worker output must be new.' }
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$install = & $vswhere -all -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if ($LASTEXITCODE -ne 0 -or -not $install) { throw 'Local Visual C++ x64 Build Tools not found.' }
$vcvars = Join-Path $install 'VC\Auxiliary\Build\vcvars64.bat'
$source = Join-Path $PSScriptRoot 'native_windows_worker.c'
$object = [IO.Path]::ChangeExtension($executable, '.obj')
if ((Test-Path -LiteralPath $object) -or (@($vcvars,$source,$executable,$object) -match '[%!"\r\n]')) {
    throw 'Unsafe or existing build path.'
}
$start = [Diagnostics.ProcessStartInfo]::new()
$start.FileName = Join-Path $env:SystemRoot 'System32\cmd.exe'
$start.UseShellExecute = $false
$define = if ($Kind -eq 'Worker') { '/DARKAON_OFFLINE_WORKER=1' } else { '' }
$libraries = if ($Kind -eq 'Worker') { 'bcrypt.lib' } else { 'advapi32.lib ws2_32.lib' }
$start.Arguments = '/d /s /v:off /c "call "{0}" && cl /nologo /W4 /WX /O2 /MT {4} /Fo"{1}" /Fe"{2}" "{3}" /link /INCREMENTAL:NO /Brepro {5}"' -f $vcvars,$object,$executable,$source,$define,$libraries
$process = [Diagnostics.Process]::Start($start)
try {
    if (-not $process.WaitForExit(60000)) { throw 'Local MSVC compilation timed out.' }
    if ($process.ExitCode -ne 0) { throw 'Local MSVC compilation failed.' }
} finally { $process.Dispose() }
Remove-Item -LiteralPath $object
