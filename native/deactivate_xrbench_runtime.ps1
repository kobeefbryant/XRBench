<#
.SYNOPSIS
    Restore the previous Windows Active OpenXR Runtime (e.g. Virtual Desktop, SteamVR, Oculus)
    that was backed up by native\activate_xrbench_runtime.ps1.
#>
param([int]$MessageTime = 3)
$ErrorActionPreference = 'Stop'

if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]'Administrator')) {
    Write-Output "Relaunching with Administrator privileges ..."
    Start-Process -FilePath PowerShell.exe -Verb Runas -Wait -ArgumentList ("-ExecutionPolicy Bypass -File `"" + $PSCommandPath + "`" -MessageTime $MessageTime")
    exit 0
}

$regPath = 'HKLM:\SOFTWARE\Khronos\OpenXR\1'
$prev = (Get-ItemProperty -Path $regPath -Name 'PreviousActiveRuntime' -ErrorAction SilentlyContinue).PreviousActiveRuntime
if ($null -ne $prev -and $prev -ne '') {
    Set-ItemProperty -Path $regPath -Name 'ActiveRuntime' -Value $prev
    Remove-ItemProperty -Path $regPath -Name 'PreviousActiveRuntime' -ErrorAction SilentlyContinue
    Write-Output "Restored previous OpenXR ActiveRuntime: $prev"
} else {
    Write-Output "No PreviousActiveRuntime backup found in HKLM:\SOFTWARE\Khronos\OpenXR\1."
}
Start-Sleep -Seconds $MessageTime
