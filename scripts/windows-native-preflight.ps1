#Requires -Version 5.1
<#
.SYNOPSIS
    Read-only inventory for the ARKAON Native V1 administrator handoff.
.NOTES
    Does not create users, change ACLs, register tasks, read key contents, or launch work.
    Matching names and visible ACLs do not certify OS isolation or authorization.
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$account = 'ARKAONNativeWorkerV1'
$taskName = 'ARKAON-Native-Independent-V1'
$root = 'C:\ProgramData\ARKAON-Native-V1'
$principal = [Security.Principal.WindowsPrincipal]::new(
    [Security.Principal.WindowsIdentity]::GetCurrent()
)

$localUser = $null
$accountQuery = 'not-found'
try {
    $localUser = Get-LocalUser -Name $account -ErrorAction Stop
    $accountQuery = 'found'
} catch {
    if ($_.CategoryInfo.Category -ne 'ObjectNotFound') { $accountQuery = 'unavailable' }
}

$isAdministrator = $null
if ($null -ne $localUser) {
    try {
        $members = Get-LocalGroupMember -SID 'S-1-5-32-544' -ErrorAction Stop
        $isAdministrator = @($members | Where-Object { $_.SID -eq $localUser.SID }).Count -ne 0
    } catch { $isAdministrator = $null }
}

$task = $null
$taskQuery = 'absent-or-not-visible'
try {
    $tasks = @(Get-ScheduledTask -TaskPath '\' -ErrorAction Stop |
        Where-Object TaskName -eq $taskName)
    if ($tasks.Count -eq 1) {
        $task = $tasks[0]
        $taskQuery = 'found'
    }
} catch { $taskQuery = 'unavailable' }

$paths = foreach ($path in @($root, "$root\program", "$root\protected", "$root\workspace")) {
    $aclProtected = $null
    $entryState = 'absent'
    try {
        $entry = Get-Item -LiteralPath $path -Force -ErrorAction Stop
        if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            $entryState = 'reparse-point'
        } elseif (-not $entry.PSIsContainer) {
            $entryState = 'not-directory'
        } else {
            $entryState = 'directory'
            try { $aclProtected = (Get-Acl -LiteralPath $path).AreAccessRulesProtected }
            catch { $entryState = 'acl-unavailable' }
        }
    } catch {
        if ($_.CategoryInfo.Category -ne 'ObjectNotFound') { $entryState = 'unavailable' }
    }
    [pscustomobject]@{ path = $path; state = $entryState; inheritance_disabled = $aclProtected }
    if ($path -eq $root -and $entryState -ne 'directory') { break }
}

[ordered]@{
    administrator_token = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    account = $account
    account_query = $accountQuery
    direct_admin_membership = $isAdministrator
    task = $taskName
    task_query = $taskQuery
    task_logon_type = if ($null -ne $task) { $task.Principal.LogonType.ToString() } else { $null }
    task_run_level = if ($null -ne $task) { $task.Principal.RunLevel.ToString() } else { $null }
    roots = @($paths)
    isolation_verified = $false
    execution_allowed = $false
} | ConvertTo-Json -Depth 4
