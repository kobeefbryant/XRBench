<#
.SYNOPSIS
    Activate XRBench's out-of-process OpenXR Simulator runtime (native\openxr_simulator\bin\openxr_simulator.json).
    Preserves any existing PreviousActiveRuntime (e.g. Virtual Desktop) so deactivate_simulator.ps1 restores it cleanly.
#>
param([int]$MessageTime = 3)
$ErrorActionPreference = 'Stop'

$jsonPath = Join-Path $PSScriptRoot 'openxr_simulator\bin\openxr_simulator.json'
if (-not (Test-Path -LiteralPath $jsonPath)) {
    throw "Manifest not found: $jsonPath. Run native\build_native.ps1 first."
}
$jsonPath = (Resolve-Path -LiteralPath $jsonPath).Path

if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]'Administrator')) {
    Write-Output "Relaunching with Administrator privileges ..."
    Start-Process -FilePath PowerShell.exe -Verb Runas -Wait -ArgumentList ("-ExecutionPolicy Bypass -File `"" + $PSCommandPath + "`" -MessageTime $MessageTime")
    exit 0
}

$regPath = 'HKLM:\SOFTWARE\Khronos\OpenXR\1'
if (-not (Test-Path -LiteralPath $regPath)) { New-Item -Path $regPath -Force | Out-Null }

$cur = (Get-ItemProperty -Path $regPath -Name 'ActiveRuntime' -ErrorAction SilentlyContinue).ActiveRuntime
$prev = (Get-ItemProperty -Path $regPath -Name 'PreviousActiveRuntime' -ErrorAction SilentlyContinue).PreviousActiveRuntime
if ($null -eq $prev -and $null -ne $cur -and $cur -notmatch 'openxr_simulator\.json$') {
    Set-ItemProperty -Path $regPath -Name 'PreviousActiveRuntime' -Value $cur
}

Set-ItemProperty -Path $regPath -Name 'ActiveRuntime' -Value $jsonPath
Write-Output "XRBench out-of-process OpenXR runtime activated: $jsonPath"
Start-Sleep -Seconds $MessageTime
