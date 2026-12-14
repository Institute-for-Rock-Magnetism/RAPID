#Requires -Version 5.1
# -Skip limits new shortcuts. Only the independent driver can be omitted from compilation.
[CmdletBinding()]
param(
    [string]$Python = $env:RAPIDPY_BUILD_PYTHON,
    [switch]$NoDesktop,
    [string[]]$Skip = @()
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$apps = Import-PowerShellDataFile (Join-Path $PSScriptRoot 'windows_apps.psd1')
$Skip = @($Skip -split ',' | ForEach-Object { $_.Trim() })
$selected = @($apps.Keys | Where-Object { -not $apps[$_].Retired -and $_ -notin $Skip })
if (-not $selected.Count) { return }
if (-not $Python) {
    $venv = Join-Path $repo '.venv\Scripts\python.exe'
    $Python = if (Test-Path -LiteralPath $venv) { $venv } else { 'python.exe' }
}
$Python = (Get-Command $Python -CommandType Application -ErrorAction Stop).Source
if ($selected -ne 'install_fwbell_drivers') {
    # The shared builder checks every launcher before installing the suite.
    $includeDriver = 'install_fwbell_drivers' -in $selected
    & (Join-Path $repo 'installer\build_rapid_main.ps1') -Python $Python -App $selected -NoDesktop:$NoDesktop -IncludeDriver:$includeDriver
} else {
    & $Python -m PyInstaller --noconfirm --distpath (Join-Path $repo 'dist') --workpath (Join-Path $repo 'build') (Join-Path $repo 'installer\install_fwbell_drivers.spec')
    if ($LASTEXITCODE) { throw 'Driver installer build failed.' }
    if ($env:RAPIDPY_SKIP_INSTALL -ne '1') {
        & (Join-Path $PSScriptRoot 'install_windows_apps.ps1') -App $selected -NoDesktop:$NoDesktop
    }
}
